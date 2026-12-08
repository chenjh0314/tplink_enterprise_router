from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorStateClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfDataRate, UnitOfInformation
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import TPLinkEnterpriseRouterCoordinator


@dataclass
class TPLinkEnterpriseRouterSensorRequiredKeysMixin:
    value: Callable[[Any], Any]
    attrs: Callable[[Any], Any]


@dataclass
class TPLinkEnterpriseRouterSensorEntityDescription(
    SensorEntityDescription, TPLinkEnterpriseRouterSensorRequiredKeysMixin
):
    pass


SENSOR_TYPES: tuple[TPLinkEnterpriseRouterSensorEntityDescription, ...] = (
    TPLinkEnterpriseRouterSensorEntityDescription(
        key="wireless_clients_total",
        name="Total Wireless Clients",
        translation_key="wireless_clients_total",
        icon="mdi:access-point-network",
        state_class=SensorStateClass.TOTAL,
        value=lambda status: status['wireless_host_count'],
        attrs=lambda status: {
            "hosts": status['wireless_hosts'],
            "ap_connected_hosts": status['ap_connected_hosts'],
        }
    ),
    TPLinkEnterpriseRouterSensorEntityDescription(
        key="wired_clients_total",
        name="Total Wired Clients",
        translation_key="wired_clients_total",
        icon="mdi:cable-data",
        state_class=SensorStateClass.TOTAL,
        value=lambda status: status['wired_host_count'],
        attrs=lambda status: {
            "hosts": status['wired_hosts'],
        }
    ),
    TPLinkEnterpriseRouterSensorEntityDescription(
        key="clients_total",
        name="Total Clients",
        translation_key="clients_total",
        icon="mdi:account-multiple",
        state_class=SensorStateClass.TOTAL,
        value=lambda status: status['host_count'],
        attrs=lambda status: {
            "hosts": status['hosts'],
            "ssid_host_count": status['ssid_host_count'],
        }
    ),
    TPLinkEnterpriseRouterSensorEntityDescription(
        key="cpu_used",
        name="CPU Used",
        translation_key="cpu_used",
        icon="mdi:cpu-64-bit",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
        value=lambda status: status['cpu_used'],
        attrs=lambda status: {}
    ),
    TPLinkEnterpriseRouterSensorEntityDescription(
        key="memory_used",
        name="Memory Used",
        translation_key="memory_used",
        icon="mdi:memory",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
        value=lambda status: status['memory_used'],
        attrs=lambda status: {}
    ),
    TPLinkEnterpriseRouterSensorEntityDescription(
        key="wan_count",
        name="WAN Count",
        translation_key="wan_count",
        icon="mdi:wan",
        value=lambda status: status['wan_count'],
        attrs=lambda status: {}
    ),
    TPLinkEnterpriseRouterSensorEntityDescription(
        key="ap_count",
        name="AP Count",
        translation_key="ap_count",
        icon="mdi:access-point",
        value=lambda status: status['ap_count'],
        attrs=lambda status: {
            "list": status['ap_list'],
        }
    ),
    TPLinkEnterpriseRouterSensorEntityDescription(
        key="ap_online_count",
        name="AP Online Count",
        translation_key="ap_online_count",
        icon="mdi:access-point-check",
        value=lambda status: status['ap_online_count'],
        attrs=lambda status: {
            "list": status['ap_online_list'],
        }
    ),
TPLinkEnterpriseRouterSensorEntityDescription(
        key="ap_offline_count",
        name="AP Offline Count",
        translation_key="ap_offline_count",
        icon="mdi:access-point-remove",
        value=lambda status: status['ap_offline_count'],
        attrs=lambda status: {
            "list": status['ap_offline_list'],
        }
    ),
)


def _find_port(status, port_num):
    """Return the parsed dict for one physical port."""
    return next(
        (p for p in status.get("ports", []) if p.get("port_num") == str(port_num)),
        {},
    )


def _port_value(port_num, field, default=None):
    """Build a value callable bound to a specific port (avoids late binding)."""
    return lambda status: _find_port(status, port_num).get(field, default)


def _wan_value(key):
    """Build a value callable bound to one WAN key (avoids late binding).

    Reading from the live ``status`` on each update (instead of capturing the
    ``wan_state`` loop variable at setup time) makes WAN state sensors refresh
    correctly and prevents multiple WANs from all showing the last one's state.
    """
    return lambda status: next(
        (w.get("state") for w in status.get("wan_states", [])
         if w.get("key") == key),
        None,
    )


def _port_attrs(port_num):
    """Build an attrs callable with the common port details."""
    def _attrs(status):
        p = _find_port(status, port_num)
        return {
            "port": p.get("port"),
            "port_type": p.get("port_type"),
            "pse_inner_port": p.get("pse_inner_port"),
            "link_speed": p.get("link_speed"),
            "link_duplex": p.get("link_duplex"),
            "wan_interface": p.get("wan_interface"),
            "ip": p.get("ip"),
            "online_status": p.get("online_status"),
            "online_time": p.get("online_time"),
            "tx_unicast": p.get("tx_unicast"),
            "rx_unicast": p.get("rx_unicast"),
            "tx_multicast": p.get("tx_multicast"),
            "rx_multicast": p.get("rx_multicast"),
            "tx_broadcast": p.get("tx_broadcast"),
            "rx_broadcast": p.get("rx_broadcast"),
            "undersize_frame": p.get("undersize_frame"),
            "oversize_frame": p.get("oversize_frame"),
        }
    return _attrs


async def async_setup_entry(
        hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: TPLinkEnterpriseRouterCoordinator = hass.data[DOMAIN][entry.entry_id]

    sensors = []

    for description in SENSOR_TYPES:
        sensors.append(TPLinkEnterpriseRouterSensor(coordinator, description))

    """ Create dynamic Wan sensors """
    wan_states = coordinator.status.get("wan_states", [])
    for wan_state in wan_states:
        key = wan_state.get("key")
        sensors.append(TPLinkEnterpriseRouterSensor(
            coordinator,
            TPLinkEnterpriseRouterSensorEntityDescription(
                key=f"wan_state_{key}",
                name=f"WAN{key} State",
                translation_key=f"wan_{key}_state",
                icon="mdi:wan",
                value=_wan_value(key),
                attrs=lambda status: {}
            ),
        ))

    """ Create dynamic per-port sensors (PoE, link, traffic).

    Older firmwares without the `port` module return no `ports` key, so no
    entities are created for them and nothing breaks.
    """
    ports = coordinator.status.get("ports", [])
    if ports:
        sensors.append(TPLinkEnterpriseRouterSensor(
            coordinator,
            TPLinkEnterpriseRouterSensorEntityDescription(
                key="poe_port_count",
                name="PoE Port Count",
                icon="mdi:power-socket",
                value=lambda status: status.get("poe_port_count", 0),
                attrs=lambda status: {
                    "ports": [p["port"] for p in status.get("ports", []) if p.get("poe_support")]
                },
            ),
        ))

        for port in ports:
            num = port.get("port_num")

            # Link state (has rich attributes)
            sensors.append(TPLinkEnterpriseRouterSensor(
                coordinator,
                TPLinkEnterpriseRouterSensorEntityDescription(
                    key=f"port_{num}_link",
                    name=f"Port {num} Link",
                    icon="mdi:ethernet-cable",
                    value=_port_value(num, "link_status"),
                    attrs=_port_attrs(num),
                ),
            ))

            # PoE enable state, only for ports that support PoE
            if port.get("poe_support"):
                sensors.append(TPLinkEnterpriseRouterSensor(
                    coordinator,
                    TPLinkEnterpriseRouterSensorEntityDescription(
                        key=f"port_{num}_poe",
                        name=f"Port {num} PoE",
                        icon="mdi:power",
                        value=_port_value(num, "poe_enable"),
                        attrs=lambda status, n=num: {
                            "pse_inner_port": _find_port(status, n).get("pse_inner_port")
                        },
                    ),
                ))

            # Realtime rates (KB/s per TP-Link firmware) - only meaningful
            # while the link is up; None values are rendered unavailable by HA.
            for field, label, icon in (
                ("tx_bps", "Upload Rate", "mdi:upload-network"),
                ("rx_bps", "Download Rate", "mdi:download-network"),
            ):
                sensors.append(TPLinkEnterpriseRouterSensor(
                    coordinator,
                    TPLinkEnterpriseRouterSensorEntityDescription(
                        key=f"port_{num}_{field}",
                        name=f"Port {num} {label}",
                        icon=icon,
                        state_class=SensorStateClass.MEASUREMENT,
                        native_unit_of_measurement=UnitOfDataRate.KILOBYTES_PER_SECOND,
                        suggested_display_precision=1,
                        value=_port_value(num, field),
                        attrs=lambda status, n=num: {
                            "link_status": _find_port(status, n).get("link_status")
                        },
                    ),
                ))

            # Cumulative byte counters
            for field, label, icon in (
                ("tx_all", "Uploaded", "mdi:arrow-up-bold"),
                ("rx_all", "Downloaded", "mdi:arrow-down-bold"),
            ):
                sensors.append(TPLinkEnterpriseRouterSensor(
                    coordinator,
                    TPLinkEnterpriseRouterSensorEntityDescription(
                        key=f"port_{num}_{field}",
                        name=f"Port {num} {label}",
                        icon=icon,
                        state_class=SensorStateClass.TOTAL_INCREASING,
                        native_unit_of_measurement=UnitOfInformation.BYTES,
                        device_class=SensorDeviceClass.DATA_SIZE,
                        suggested_display_precision=1,
                        value=_port_value(num, field),
                        attrs=lambda status, n=num: {
                            "link_status": _find_port(status, n).get("link_status")
                        },
                    ),
                ))

    async_add_entities(sensors, False)


class TPLinkEnterpriseRouterSensor(
    CoordinatorEntity[TPLinkEnterpriseRouterCoordinator], SensorEntity
):
    entity_description: TPLinkEnterpriseRouterSensorEntityDescription

    def __init__(
            self,
            coordinator: TPLinkEnterpriseRouterCoordinator,
            description: TPLinkEnterpriseRouterSensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)

        self.entity_id = f"sensor.{DOMAIN}_{description.key}_{coordinator.unique_id}"
        self._attr_unique_id = f"{DOMAIN}_{description.key}_{coordinator.unique_id}"
        self._attr_device_info = coordinator.device_info
        self.entity_description = description
        self._attr_has_entity_name = True
        self._attr_native_value = self.entity_description.value(self.coordinator.status)
        self._attr_extra_state_attributes = self.entity_description.attrs(self.coordinator.status)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._attr_native_value = self.entity_description.value(self.coordinator.status)
        self._attr_extra_state_attributes = self.entity_description.attrs(self.coordinator.status)
        self.async_write_ha_state()
