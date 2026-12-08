import logging

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed, IntegrationError

from .client import TPLinkEnterpriseRouterClient
from .const import (
    DOMAIN,
    DEFAULT_INSTANCE_NAME,
    DEFAULT_HOST,
)

_LOGGER = logging.getLogger(__name__)


class TPLinkEnterpriseRouterConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    async def async_step_user(self, user_input=None):
        errors = {}
        # Keep everything the user typed so a failed login does not wipe the form.
        values = dict(user_input or {})

        def default(key, fallback):
            return values.get(key, fallback)

        if user_input is not None:
            if not user_input.get("host"):
                errors["host"] = "主机地址不能为空"
            if not user_input.get("username"):
                errors["username"] = "账号不能为空"
            if not user_input.get("password"):
                errors["password"] = "密码不能为空"

            if not errors:
                client = TPLinkEnterpriseRouterClient(
                    self.hass,
                    user_input["host"],
                    user_input["username"],
                    user_input["password"],
                )
                try:
                    # Fail fast on the form itself instead of creating an
                    # entry that immediately errors during setup.
                    await client.authenticate()
                except ConfigEntryAuthFailed:
                    errors["base"] = "登录失败：账号或密码错误"
                except IntegrationError as exc:
                    _LOGGER.warning("TP-Link config flow connection failed: %s", exc)
                    errors["base"] = "登录失败：无法连接到路由器，请检查主机地址和网络"
                except Exception:  # pragma: no cover - defensive
                    _LOGGER.exception("Unexpected error validating TP-Link router")
                    errors["base"] = "登录失败：未知错误"
                else:
                    try:
                        await client.logout()
                    except Exception:  # pragma: no cover - best effort
                        pass
                    return self.async_create_entry(
                        title=user_input["instance_name"],
                        data=user_input,
                    )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required("instance_name", default=default("instance_name", DEFAULT_INSTANCE_NAME)): str,
                vol.Required("host", default=default("host", DEFAULT_HOST)): str,
                vol.Required("username", default=default("username", "")): str,
                vol.Required("password", default=default("password", "")): str,
                vol.Required("update_interval", default=default("update_interval", 30)): int,
                vol.Optional("unique_id", default=default("unique_id", "default")): str,
                vol.Required("enable_host_entity", default=default("enable_host_entity", False)): bool,
                vol.Required("unstable_check_count", default=default("unstable_check_count", 5)): int,
                vol.Required("unstable_check_time", default=default("unstable_check_time", 120)): int,
                vol.Required("enable_syslog_notify_event", default=default("enable_syslog_notify_event", False)): bool,
                vol.Required("enable_syslog_poll_event", default=default("enable_syslog_poll_event", False)): bool,
                vol.Required("syslog_event", default=default("syslog_event", "syslog_receiver_message")): str,
                vol.Required("enable_dedicated_event", default=default("enable_dedicated_event", False)): bool,
                vol.Required("enable_universal_event", default=default("enable_universal_event", True)): bool,
            }),
            errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        from .options_flow import TPLinkEnterpriseRouterOptionsFlowHandler
        return TPLinkEnterpriseRouterOptionsFlowHandler(config_entry)
