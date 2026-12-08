import logging
from json import loads as json_loads
from urllib.parse import unquote
from aiohttp import ClientTimeout

from homeassistant.exceptions import HomeAssistantError, IntegrationError, ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession

_LOGGER = logging.getLogger(__name__)

# TP-Link's classic `securityEncode` / `orgAuthPwd` obfuscation, taken from
# the router's own login page JS. It lets users type the plain password shown
# on the router instead of pasting the pre-obfuscated string from F12.
_TP_SALT = "RDpbLfCPsJZ7fiv"
_TP_TABLE = (
    "yLwVl0zKqws7LgKPRQ84Mdt708T1qQ3Ha7xv3H7NyU84p21BriUWBU43odz3iP4"
    "rBL3cD02KZciXTysVXiV8ngg6vL48rPJyAUw0HurW20xqxv9aYb4M9wK1Ae0wl"
    "ro510qXeU07kV57fQMc8L6aLgMLwygtc0F10a0Dg70TOoouyFhdysuRMO51yY5"
    "ZlOZZLEal1h0t9YQW0Ko7oBwmCAHoic4HYbUyVeU3sfQ1xtXcPcf1aT303wAQhv66qzW"
)


def tp_obfuscate(password: str) -> str:
    a, b, c = _TP_SALT, password, _TP_TABLE
    out = []
    for p in range(max(len(a), len(b))):
        low = high = 187
        if p >= len(a):
            high = ord(b[p])
        elif p >= len(b):
            low = ord(a[p])
        else:
            low, high = ord(a[p]), ord(b[p])
        out.append(c[(low ^ high) % len(c)])
    return "".join(out)


def _looks_obfuscated(value: str) -> bool:
    """Heuristic: TP obfuscation output only uses chars from _TP_TABLE."""
    return bool(value) and len(value) == 15 and all(ch in _TP_TABLE for ch in value)


class SessionLostError(Exception):
    """The router dropped the session (stok expired / socket disconnected)."""


_CONN_LOSS_TYPES = {
    "ServerDisconnectedError", "ClientConnectionError", "ClientConnectorError",
    "ClientOSError", "ClientPayloadError", "ConnectionResetError",
    "ConnectionAbortedError", "OSError", "RemoteProtocolError",
}


def _is_connection_loss(exc: BaseException) -> bool:
    """True when the error means the TCP session/socket was lost."""
    return type(exc).__name__ in _CONN_LOSS_TYPES


class TPLinkEnterpriseRouterClient:
    def __init__(self, hass, host, username, password):
        self.host = host.rstrip("/")
        self.username = username
        self.password = password
        self.token = None
        self._session = async_get_clientsession(hass)

    async def authenticate(self) -> None:
        # Start clean: any previous stok may be stale (browser takeover,
        # idle timeout). Never log in with a leftover token.
        self.token = None
        # The username is always the plain router username (e.g. "admin").
        # Only the password needs TP-Link obfuscation. Accept both a plain
        # password (auto-obfuscated here) and an already obfuscated one so
        # existing configs keep working.
        candidates = (
            [self.password]
            if _looks_obfuscated(self.password)
            else [tp_obfuscate(self.password), self.password]
        )

        try:
            # The router's web UI establishes a session cookie on GET /.
            # Some firmwares refuse/hang on the login POST without it.
            try:
                await self._session.get(self.host + "/", timeout=ClientTimeout(total=5))
            except Exception as exc:  # best effort only
                _LOGGER.debug("TP-Link pre-login GET failed: %s", exc)

            for attempt, password in enumerate(candidates, start=1):
                json = await self.request(
                    self.host,
                {"method": "do", "login": {"username": self.username, "password": password}},
                timeout=5,
                )
                if isinstance(json, dict) and json.get("error_code") == 0 and json.get("stok"):
                    self.token = json["stok"]
                    return
                _LOGGER.debug("TP-Link login attempt %d rejected: %s", attempt, json)
        except IntegrationError:
            raise
        except Exception as e:
            raise IntegrationError(f"Cannot connect router at {self.host}: {type(e).__name__}: {e}") from e

        raise ConfigEntryAuthFailed("Failed to authenticate, check username and password")

    async def logout(self):
        if self.token is None:
            return

        await self.request(f"{self.host}/stok={self.token}/ds", {"method": "do", "system": {"logout": None}})

    async def reboot(self):
        if self.token is None:
            await self.authenticate()

        json = await self.request(f"{self.host}/stok={self.token}/ds", {"method": "do", "system": {"reboot": None}})

        if json.get("error_code") == -40401:
            self.token = None
            raise SessionLostError("stok still expired after bounded re-login retry")

    async def set_ap_light(self, status: str):
        if self.token is None:
            await self.authenticate()

        json = await self.request(
            f"{self.host}/stok={self.token}/ds",
            {"method": "set", "apmng_set": {"ap_led_global_switch": {"led_switch": status}}}
        )

        if json.get("error_code") == -40401:
            self.token = None
            raise SessionLostError("stok still expired after bounded re-login retry")

    async def reboot_ap(self, id_list: list):
        if self.token is None:
            await self.authenticate()

        json = await self.request(
            f"{self.host}/stok={self.token}/ds",
            {"method": "do", "apmng_status": {"ap_reboot": {"entry_id": id_list}}}
        )

        if json.get("error_code") == -40401:
            self.token = None
            raise SessionLostError("stok still expired after bounded re-login retry")

    async def set_ssid(self, serv_id, para):
        if self.token is None:
            await self.authenticate()

        json = await self.request(
            f"{self.host}/stok={self.token}/ds",
            {
                "method": "set",
                "apmng_wserv": {"table": "wlan_serv", "filter": [{"serv_id": str(serv_id)}], "para": para}
            }
        )

        if json.get("error_code") == -40401:
            self.token = None
            raise SessionLostError("stok still expired after bounded re-login retry")

    async def set_poe(self, port_num, status: str):
        """Turn PoE power on/off for one port.

        Wire format captured from the router's own PoE page:
            {"method":"set","port":{"table":"port_poe_config",
             "filter":[{"port_name":"1"}],"para":{"poe_enable":"on"}}}
        `port_num` is the plain port number (e.g. "1", "4"); status is on/off.
        """
        if self.token is None:
            await self.authenticate()

        json = await self.request(
            f"{self.host}/stok={self.token}/ds",
            {
                "method": "set",
                "port": {
                    "table": "port_poe_config",
                    "filter": [{"port_name": str(port_num)}],
                    "para": {"poe_enable": status},
                },
            },
        )

        if json.get("error_code") == -40401:
            self.token = None
            raise SessionLostError("stok still expired after bounded re-login retry")

        if json.get("error_code") != 0:
            raise HomeAssistantError(f"Failed to set PoE on port {port_num}: {json}")

        return json

    async def poe_repower(self, port_nums):
        """Power-cycle PoE on one or more ports (the page's "重新上电" action).

        `port_nums` may be a single number/string or an iterable of them.
        Wire format (verified against the device):
            {"method":"do","port":{"poe_repower":{"port_name":["1"]}}}
        Downstream PoE devices briefly lose power and reboot.
        """
        if self.token is None:
            await self.authenticate()

        if isinstance(port_nums, (str, int)):
            port_nums = [port_nums]
        names = [str(p) for p in port_nums]

        json = await self.request(
            f"{self.host}/stok={self.token}/ds",
            {"method": "do", "port": {"poe_repower": {"port_name": names}}},
        )

        if json.get("error_code") == -40401:
            self.token = None
            raise SessionLostError("stok still expired after bounded re-login retry")

        if json.get("error_code") != 0:
            raise HomeAssistantError(f"Failed to repower PoE ports {names}: {json}")

        return json

    async def set_poe_auto_repower(self, enable: str, weekday: str, hour: str, minute: str):
        """Configure scheduled PoE power-cycle.

        Wire format from the PoE form component:
            {"method":"set","port":{"poeAutoRepower":
             {"enable":"on","weekday":"127","hour":"00","min":"00"}}}
        The device API uses snake_case keys: poe_auto_repower and min.
        """
        if self.token is None:
            await self.authenticate()

        para = {
            "enable": enable,
            "weekday": str(weekday),
            "hour": str(hour),
            "min": str(minute),
        }
        json = await self.request(
            f"{self.host}/stok={self.token}/ds",
            {"method": "set", "port": {"poe_auto_repower": para}},
        )

        if json.get("error_code") == -40401:
            self.token = None
            raise SessionLostError("stok still expired after bounded re-login retry")

        if json.get("error_code") != 0:
            raise HomeAssistantError(f"Failed to set PoE auto repower: {json}")

        return json

    async def get_syslog(self, count: int):
        if self.token is None:
            await self.authenticate()

        json = await self.request(
            f"{self.host}/stok={self.token}/ds",
            {"method":"do","system":{"read_logs":{"page":"1","num_per_page":str(count)}}}
        )

        if json.get("error_code") == -40401:
            self.token = None
            raise SessionLostError("stok still expired after bounded re-login retry")

        return json

    async def get_status(self):
        if self.token is None:
            await self.authenticate()

        json = await self.request(
            f"{self.host}/stok={self.token}/ds",
            {
                "method": "get",
                "host_management": {
                    "name": "host_count_info",
                    "table": "host_info"
                },
                "system": {
                    "name": [
                        "cpu_usage",
                        "mem_usage",
                        "device_info"
                    ]
                },
                "online_check": {"table": "state", "name": "state"},
                # "apmng_status": {
                #     "name": "apmng_status"
                # },
                "apmng_set": {
                    "table": "ap_list",
                    "filter": [
                        {"group_id": "0", "ap_role": "re_all"}, {"group_id": "0"}
                    ],
                    "para": {"start": 0, "end": 499}
                },
                "apmng_wserv": {
                    "table": "wlan_serv", "filter": {"network_type": ["1", "2", "3"]},
                    "para": {"start": 0, "end": 9}
                },
                # Port / PoE data. One request returns three tables via `name`:
                #   port            - config + cumulative counters
                #   port_status     - live link state + rates
                #   port_poe_config - PoE page's authoritative on/off table
                # Older firmwares (e.g. R479GPE-AC 2.0.9) do not have this module:
                # they simply return empty lists, which process_data tolerates.
                "port": {"name": ["port", "port_status", "port_poe_config", "poe_auto_repower"]}
            })

        """ Authenticate before request """
        if json.get("error_code") == -40401:
            self.token = None
            raise SessionLostError("stok still expired after bounded re-login retry")

        return self.process_data(json)

    def process_data(self, json):
        system = json.get("system", {})

        """ Calculate cpu used """
        cpu_usage = system.get('cpu_usage') or {}
        cpu_usages = [int(v) for v in cpu_usage.values()]
        cpu_used = sum(cpu_usages) / len(cpu_usages) if cpu_usages else 0

        """ Router returns mem as a string (e.g. '44'); HA sensors with a
        state_class require a numeric native_value. """
        mem_raw = system.get('mem_usage', {}).get('mem')
        try:
            mem_used = float(mem_raw)
        except (TypeError, ValueError):
            mem_used = None

        """ Calculate Wan count and status """
        _online_check = json.get("online_check", {})
        state_dict = _online_check.get("state", {})
        wan_states = [
            {"key": k.replace("state_", ""), **v}
            for k, v in state_dict.items()
        ]
        wan_count = _online_check.get("count", {}).get("state", None)

        """ Calculate hosts """
        hosts = json['host_management']['host_info']
        clean_hosts = [list(item.values())[0] for item in hosts]
        local_ip = next((host['ip'] for host in clean_hosts if host['is_cur_host']), None)
        clean_hosts = [
            {key: unquote(item.get(key, ''))
             for key in
             ['connect_date', 'rssi', 'ip', 'hostname', 'connect_time', 'mac', 'type',
              'ssid', 'freq_name', 'ap_name', 'state']
             if key in item} for item in clean_hosts
        ]
        wireless_hosts = [
            {k: v for k, v in host.items() if k != "type"}
            for host in clean_hosts if host.get("type") == "wireless"
        ]
        wired_hosts = [
            {k: v for k, v in host.items() if k != "type"}
            for host in clean_hosts if host.get("type") == "wired"
        ]
        # Use the flattened ``clean_hosts`` (real host dicts), not the raw
        # ``hosts`` rows which are shaped like {port_key: {host fields}}.
        # Reading .get('ap_name') off a raw row always returned None, so this
        # mapping was permanently empty.
        ap_connected_hosts = {
            ap_name: [
                host
                for host in clean_hosts
                if host.get('ap_name') == ap_name and host.get('type') == 'wireless' and host.get('ip')
            ]
            for ap_name in set(
                host.get('ap_name', '')
                for host in clean_hosts
                if host.get('ap_name') and host.get('type') == 'wireless' and host.get('ip')
            )
        }

        """ Calculate SSID count """
        host_count_info = json['host_management']['host_count_info']
        if 'ssid_host_count' in host_count_info and host_count_info['ssid_host_count']:
            ssid_host_count = [{"ssid": key, "count": value} for key, value in
                               host_count_info['ssid_host_count'].items()]
        else:
            ssid_counts = {}
            for host_info in clean_hosts:
                if host_info.get("type") == "wireless" and host_info.get("ssid"):
                    ssid = host_info.get("ssid")
                    if ssid in ssid_counts:
                        ssid_counts[ssid] += 1
                    else:
                        ssid_counts[ssid] = 1
            ssid_host_count = [{"ssid": ssid, "count": count} for ssid, count in ssid_counts.items()]

        if ('wired_host_count' in host_count_info and
                'wireless_host_count' in host_count_info):
            wired_host_count = host_count_info['wired_host_count']
            wireless_host_count = host_count_info['wireless_host_count']
        else:
            wired_host_count = len(wired_hosts)
            wireless_host_count = len(wireless_hosts)

        ap_list = json.get("apmng_set", {}).get("ap_list", [])
        ap_list = [inner_dict for item in ap_list for inner_dict in item.values()]
        ap_list = [{key: unquote(item[key]) for key in ['entry_name', 'entry_id', 'mac', 'status', 'led'] if key in item} for
                   item in ap_list]
        ap_count = len(ap_list)
        ap_online_count = sum(1 for ap in ap_list if ap.get("status") == "2")
        ap_offline_count = sum(1 for ap in ap_list if ap.get("status") != "2")
        ap_online_list = [ap for ap in ap_list if ap.get("status") == "2"]
        ap_offline_list = [ap for ap in ap_list if ap.get("status") != "2"]

        """ Get SSID List """
        ssid_list = json.get("apmng_wserv", {}).get("wlan_serv", [])
        ssid_list = [{key: unquote(item[key]) for key in ['ssid', 'enable', 'serv_id'] if key in item} for dict in ssid_list for
                     item in dict.values()]

        """ Calculate per-port PoE / link / traffic data.

        `port` module returns two tables keyed by port_N:
          - `port`: config + cumulative counters (poe_enable, tx_all, rx_all ...)
          - `port_status`: live link state + rates (tx_bps, rx_bps, wan_interface ...)

        Missing module / empty tables are tolerated so older firmwares without
        this module keep working unchanged.
        """
        port_module = json.get("port", {}) or {}

        def _flatten(table_name):
            rows = port_module.get(table_name, []) or []
            result = {}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                for port_key, values in row.items():
                    if isinstance(values, dict):
                        result[port_key] = values
            return result

        port_cfg = _flatten("port")
        port_status = _flatten("port_status")
        # The PoE settings page reads/writes `port_poe_config`; it is the
        # authoritative source for on/off. Older firmware lacks this table,
        # so fall back to `port.poe_enable` when it is absent.
        port_poe_cfg = _flatten("port_poe_config")

        def _to_float(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        def _to_rate(value):
            """Realtime rates are the string '-' while a port is idle.

            Coerce non-numeric values to 0.0 so HA shows 0.0 kB/s instead of
            an 'unknown' state for every port.
            """
            try:
                return float(value)
            except (TypeError, ValueError):
                return 0.0

        ports = []
        for port_key in sorted(set(port_cfg) | set(port_status),
                               key=lambda k: int(k.split("_")[-1]) if k.split("_")[-1].isdigit() else 999):
            cfg = port_cfg.get(port_key, {})
            sta = port_status.get(port_key, {})
            num = port_key.split("_")[-1]

            poe_row = port_poe_cfg.get(port_key, {})
            # PoE-capable ports advertise poe_support == "1" (prefer the
            # authoritative table, fall back to the generic port table).
            support_raw = poe_row.get("poe_support", cfg.get("poe_support", "0"))
            poe_support = str(support_raw) == "1"
            # Read on/off from the PoE page's table first, then fall back.
            poe_enable = poe_row.get("poe_enable", cfg.get("poe_enable")) if poe_support else None
            # poe_status is the hardware's actual power-delivery detection.
            poe_status = poe_row.get("poe_status") if poe_support else None

            ports.append({
                "port": port_key,
                "port_num": num,
                "poe_support": poe_support,
                "poe_enable": poe_enable,
                "poe_status": poe_status,
                "pse_inner_port": cfg.get("pse_inner_port"),
                "port_state": cfg.get("port_state") or sta.get("link_status"),
                "link_status": sta.get("link_status") or cfg.get("port_state"),
                "link_speed": cfg.get("link_speed") if cfg.get("link_speed") != "---" else sta.get("link_speed"),
                "link_duplex": cfg.get("link_duplex"),
                "enable": cfg.get("enable"),
                "port_type": cfg.get("port_type"),
                "wan_interface": sta.get("wan_interface"),
                "ip": sta.get("ip"),
                "online_status": sta.get("online_status"),
                "online_time": sta.get("online_time"),
                "tx_bps": _to_rate(sta.get("tx_bps")),
                "rx_bps": _to_rate(sta.get("rx_bps")),
                "tx_all": _to_float(cfg.get("tx_all")),
                "rx_all": _to_float(cfg.get("rx_all")),
                "tx_unicast": _to_float(cfg.get("tx_unicast")),
                "rx_unicast": _to_float(cfg.get("rx_unicast")),
                "tx_multicast": _to_float(cfg.get("tx_multicast")),
                "rx_multicast": _to_float(cfg.get("rx_multicast")),
                "tx_broadcast": _to_float(cfg.get("tx_broadcast")),
                "rx_broadcast": _to_float(cfg.get("rx_broadcast")),
                "undersize_frame": _to_float(cfg.get("undersize_frame")),
                "oversize_frame": _to_float(cfg.get("oversize_frame")),
            })

        return {
            "hosts": clean_hosts,
            "hosts_dict": {str(item["mac"]): item for item in clean_hosts},
            "wireless_hosts": wireless_hosts,
            "wired_hosts": wired_hosts,
            "ap_connected_hosts": ap_connected_hosts,
            "host_count": len(hosts),
            "wired_host_count": wired_host_count,
            "wireless_host_count": wireless_host_count,
            "ssid_host_count": ssid_host_count,
            "cpu_used": cpu_used,
            "memory_used": mem_used,
            "wan_states": wan_states,
            "wan_count": wan_count,
            "device_info": system.get("device_info"),
            "ap_count": ap_count,
            "ap_list": ap_list,
            "ap_online_count": ap_online_count,
            "ap_online_list": ap_online_list,
            "ap_offline_count": ap_offline_count,
            "ap_offline_list": ap_offline_list,
            "ssid_list": ssid_list,
            "local_ip": local_ip,
            "ports": ports,
            "poe_port_count": sum(1 for p in ports if p["poe_support"]),
            "poe_auto_repower": port_module.get("poe_auto_repower") or {},
        }

    async def request(self, url, payload, timeout=5, _auth_retry=0):
        headers = {
            "Content-Type": "application/json; charset=UTF-8",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": self.host + "/",
            "Origin": self.host,
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        }
        client_timeout = ClientTimeout(total=timeout, connect=5)
        safe_payload = payload
        if isinstance(payload, dict) and isinstance(payload.get("login"), dict):
            safe_payload = {**payload, "login": {**payload["login"], "password": "<hidden>"}}

        # A business request carries its stok in the URL; after re-login the
        # token changes, so the URL must be rebuilt before retrying.
        def _retry_url() -> str:
            return f"{self.host}/stok={self.token}/ds" if "/stok=" in url else url

        try:
            async with self._session.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=client_timeout,
            ) as response:
                body = await response.text()
                if response.status != 200:
                    raise IntegrationError(f"HTTP {response.status} from {url}: {body[:300]!r}")
                try:
                    data = json_loads(body)
                except ValueError as exc:
                    raise IntegrationError(f"Non-JSON response from {url}: {body[:300]!r}") from exc

                if (isinstance(data, dict) and data.get("error_code") == -40401
                        and _auth_retry < 1 and self.token is not None):
                    # stok expired. Re-login ONCE and retry ONCE. This is
                    # deliberately bounded: the old code recursed without
                    # limit, flooding the router and hanging the whole device.
                    #
                    # ``self.token is not None`` is critical: authenticate()
                    # itself calls request() with a *plain* login payload and
                    # no stok. If a firmware ever returned -40401 to that
                    # login request, re-entering authenticate() here would be
                    # unbounded recursion (the exact flood we must avoid).
                    # With the guard, a login response is simply returned to
                    # authenticate(), which handles it via its candidates loop.
                    self.token = None
                    await self.authenticate()
                    return await self.request(
                        _retry_url(), payload, timeout, _auth_retry + 1
                    )
                return data

        except IntegrationError:
            raise
        except TimeoutError as e:
            raise IntegrationError(
                f"Request to {url} timed out after {timeout}s (payload: {safe_payload})"
            ) from e
        except Exception as e:
            if (_is_connection_loss(e) and _auth_retry < 1
                    and self.token is not None):
                # Socket dropped (e.g. single-session takeover). Re-login
                # ONCE and retry ONCE - never loop forever.
                self.token = None
                try:
                    await self.authenticate()
                    return await self.request(
                        _retry_url(), payload, timeout, _auth_retry + 1
                    )
                except Exception:
                    pass
            if _is_connection_loss(e):
                raise SessionLostError(
                    f"Connection lost to {self.host}: {type(e).__name__}: {e}"
                ) from e
            raise IntegrationError(
                f"Fail to request host: {self.host} payload: {safe_payload} "
                f"error: {type(e).__name__}: {e!r}"
            ) from e
