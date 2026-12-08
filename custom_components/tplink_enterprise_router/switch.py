from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import TPLinkEnterpriseRouterCoordinator


@dataclass
class TPLinkEnterpriseRouterSwitchEntityDescriptionMixin:
    method: Callable[[TPLinkEnterpriseRouterCoordinator, str, bool], Any]
    property: str


@dataclass
class TPLinkEnterpriseRouterSwitchEntityDescription(
    SwitchEntityDescription,
    TPLinkEnterpriseRouterSwitchEntityDescriptionMixin
):
    pass


SWITCH_TYPES = (
    TPLinkEnterpriseRouterSwitchEntityDescription(
        key="polling",
        translation_key="polling",
        name="Polling",
        icon="mdi:toggle-switch-variant",
        property="polling",
        # No entity_category: keeps the polling toggle in the main "控制"
        # group (alongside the SSID/PoE switches) instead of "配置".
        method=lambda coordinator, prop, value: coordinator.set_polling(value),
    ),
)


async def async_setup_entry(
        hass: HomeAssistant,
        entry: ConfigEntry,
        async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]

    switches = []

    for description in SWITCH_TYPES:
        switches.append(TPLinkEnterpriseRouterSwitchEntity(coordinator, description))

    """ dynamic SSID switch

    Keep all wireless SSID switches in one contiguous, predictably ordered
    block. HA renders a device's entities in entity_id order, so a shared
    ``ssid_`` key prefix (plus a ``WiFi`` display-name prefix) makes every
    SSID — including ones added later — sort together ahead of the PoE port
    switches instead of being split apart.
    """
    ssid_list = coordinator.status.get("ssid_list", [])

    def _ssid_sort_key(ssid):
        serv_id = ssid.get("serv_id")
        try:
            return (0, int(serv_id))       # numeric service id when available
        except (TypeError, ValueError):
            return (1, str(ssid.get("ssid", "")))

    for ssid in sorted(ssid_list, key=_ssid_sort_key):
        key = ssid.get("ssid")
        serv_id = ssid.get("serv_id")
        _property = f"__SSID_{serv_id}"
        coordinator.status[_property] = ssid.get("enable") == 'on'
        switches.append(TPLinkEnterpriseRouterSwitchEntity(
            coordinator,
            TPLinkEnterpriseRouterSwitchEntityDescription(
                key=f"ssid_{key}",
                name=f"WiFi {key}",
                icon="mdi:wifi",
                property=_property,
                method=lambda coordinator, prop, value: coordinator.set_ssid(prop.replace("__SSID_", ""), {
                    "enable": "on" if value else "off"
                }),
            ),
        ))

    """ dynamic PoE port switches (only for PoE-capable ports) """
    for port in coordinator.status.get("ports", []):
        if not port.get("poe_support"):
            continue
        port_num = port["port_num"]
        _property = f"__POE_{port_num}"
        coordinator.status[_property] = port.get("poe_enable") == 'on'
        switches.append(TPLinkEnterpriseRouterSwitchEntity(
            coordinator,
            TPLinkEnterpriseRouterSwitchEntityDescription(
                key=f"poe_port_{port_num}",
                name=f"PoE port {port_num}",
                icon="mdi:power-socket-eu",
                property=_property,
                method=lambda coordinator, prop, value, n=port_num: coordinator.set_poe(n, value),
            ),
        ))

    async_add_entities(switches, False)


class TPLinkEnterpriseRouterSwitchEntity(
    CoordinatorEntity[TPLinkEnterpriseRouterCoordinator], SwitchEntity
):
    entity_description: TPLinkEnterpriseRouterSwitchEntityDescription

    def __init__(
            self,
            coordinator: TPLinkEnterpriseRouterCoordinator,
            description: TPLinkEnterpriseRouterSwitchEntityDescription,
    ) -> None:
        super().__init__(coordinator)

        self.entity_id = f"switch.{DOMAIN}_{description.key}_{coordinator.unique_id}"
        self._attr_unique_id = f"{DOMAIN}_{description.key}_{coordinator.unique_id}"
        self._attr_device_info = coordinator.device_info
        self.entity_description = description
        self._attr_has_entity_name = True

    @property
    def icon(self) -> str | None:
        """Polling switch toggles its icon with state; others use their fixed icon."""
        if self.entity_description.key == "polling":
            return "mdi:toggle-switch-variant" if self.is_on else "mdi:toggle-switch-variant-off"
        return super().icon

    @property
    def is_on(self) -> bool:
        """Return true if switch is on."""
        return self.coordinator.status[self.entity_description.property]

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the entity on."""
        await self.entity_description.method(self.coordinator, self.entity_description.property, True)
        self.coordinator.status[self.entity_description.property] = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the entity off."""
        await self.entity_description.method(self.coordinator, self.entity_description.property, False)
        self.coordinator.status[self.entity_description.property] = False
        self.async_write_ha_state()
