import asyncio
import logging

from homeassistant.components.device_tracker import ScannerEntity, SourceType
from homeassistant.components.device_tracker.config_entry import BaseTrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import translation
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import TPLinkEnterpriseRouterCoordinator
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
        hass: HomeAssistant,
        entry: ConfigEntry,
        async_add_entities: AddEntitiesCallback,
) -> None:
    if not entry.data.get("enable_host_entity", False):
        return

    coordinator: TPLinkEnterpriseRouterCoordinator = hass.data[DOMAIN][entry.entry_id]
    tracker = DeviceTracker(hass, entry, coordinator, async_add_entities)

    """ Update the status of the old devices. """
    await tracker.init()
    await tracker.create_old_hosts()

    @callback
    def coordinator_updated():
        """Update the status of the devices."""
        asyncio.create_task(async_callback())

    async def async_callback():
        await tracker.update_hosts(coordinator.status['hosts_dict'])

    entry.async_on_unload(coordinator.async_add_listener(coordinator_updated))
    coordinator_updated()


class DeviceTracker:
    disconnected_text = "disconnected"
    connected_text = "connected"

    def __init__(self,
                 hass: HomeAssistant,
                 entry: ConfigEntry,
                 coordinator: TPLinkEnterpriseRouterCoordinator,
                 async_add_entities: AddEntitiesCallback
                 ) -> None:
        self.hass = hass
        self.entry = entry
        self.store = Store(hass, version=1, key=f"{DOMAIN}_{entry.entry_id}")
        self.mac_list = []
        self.tracked: {str, TPLinkTracker} = {}
        self.coordinator = coordinator
        self.async_add_entities = async_add_entities

    @staticmethod
    def _online_macs(host_dict: dict) -> list:
        """Return MACs of clients that are actually online.

        The router's host_info keeps offline history (57 records with only 19
        online on this model). Only online clients deserve a tracker entity.
        Older client.py builds do not expose the `state` field at all - in that
        case we keep the original behaviour instead of hiding every entity.
        """
        result = []
        for mac, host in (host_dict or {}).items():
            state = (host or {}).get("state")
            if state is None or state == "online":
                result.append(str(mac))
        return result

    async def init(self):
        stored = await self._get_tracked_mac_list()
        online = self._online_macs(self.coordinator.status.get("hosts_dict", {}))

        # Drop the accumulated offline history from previous runs.
        self.mac_list = [mac for mac in stored if mac in online]
        await self._save_tracked_mac_list(self.mac_list)

        """ Setup translations """
        translations = await translation.async_get_translations(
            self.hass,
            self.hass.config.language,
            "component",
            [DOMAIN],
        )
        DeviceTracker.disconnected_text = translations.get(
            "component.tplink_enterprise_router.component.tplink_enterprise_router.entity.disconnected"
        ) or "disconnected"
        DeviceTracker.connected_text = translations.get(
            "component.tplink_enterprise_router.component.tplink_enterprise_router.entity.connected"
        ) or "connected"

    async def create_old_hosts(self):
        entities = []
        for mac in self.mac_list:
            entity = TPLinkTracker(mac, self.coordinator)
            entities.append(entity)
            self.tracked[mac] = entity
        if entities:
            self.async_add_entities(entities, False)

    async def update_hosts(self, host_dict: dict) -> None:
        online = self._online_macs(host_dict)
        added = [mac for mac in online if mac not in self.mac_list]
        removed = [mac for mac in self.mac_list if mac not in online]

        entities = []
        for mac in added:
            entity = TPLinkTracker(mac, self.coordinator)
            entities.append(entity)
            self.tracked[mac] = entity
        if entities:
            self.async_add_entities(entities, False)

        # Remove clients that went offline so the "Diagnostics" section of the
        # device page only ever shows devices that are currently connected.
        await self._remove_entities(removed)

        self.mac_list = online
        await self._save_tracked_mac_list(online)

    async def _remove_entities(self, macs: list) -> None:
        for mac in macs:
            entity = self.tracked.pop(mac, None)
            if entity is None or getattr(entity, "hass", None) is None:
                continue
            try:
                await entity.async_remove()
            except Exception as err:  # pragma: no cover - HA version differences
                _LOGGER.debug("Could not remove tracker %s: %s", mac, err)

    async def _get_tracked_mac_list(self) -> list:
        data = await self._async_load_data()
        return data.get("mac_list", [])

    async def _save_tracked_mac_list(self, mac_list: list) -> None:
        await self._async_save_data({
            "mac_list": mac_list
        })

    async def _async_load_data(self) -> dict:
        data = await self.store.async_load()
        return data or {}

    async def _async_save_data(self, data: dict) -> None:
        await self.store.async_save(data)


class TPLinkTracker(CoordinatorEntity, BaseTrackerEntity):
    """Representation of network device."""

    def __init__(
            self,
            mac,
            coordinator: TPLinkEnterpriseRouterCoordinator,
    ) -> None:
        """Initialize the tracked device."""
        self.mac = mac
        self.device = coordinator.status['hosts_dict'].get(mac, {})
        entry_key = coordinator.entry.entry_id
        self._attr_device_info = coordinator.device_info
        self._attr_unique_id = f"{DOMAIN}_host_{mac}_{entry_key}"
        self.entity_id = f"device_tracker.{DOMAIN}_host_{mac}_{entry_key}"

        super().__init__(coordinator)

    @property
    def is_connected(self) -> bool:
        """Return true if the client is connected to the network."""
        state = self.device.get("state")
        if state is not None:
            return state == "online"
        # Fallback for builds where client.py drops the state field.
        return self.device.get("mac") is not None

    @property
    def is_wired(self) -> bool:
        return self.device.get("type") == "wired"

    @property
    def source_type(self) -> str:
        """Return the source type of the client."""
        return SourceType.ROUTER

    @property
    def name(self) -> str:
        """Return the name of the client.

        Never return None - HA would fall back to the parent device name and
        every offline record would show up as an identical row in Diagnostics.
        """
        hostname = self.device.get("hostname")
        if hostname and hostname not in ("anonymous", "---"):
            return hostname
        return self.device.get("mac") or self.mac

    @property
    def hostname(self) -> str:
        """Return the hostname of the client."""
        return self.device.get('hostname')

    @property
    def mac_address(self) -> str:
        """Return the mac address of the client."""
        return self.mac

    @property
    def state(self) -> str:
        if not self.is_connected:
            return DeviceTracker.disconnected_text
        if self.is_wired:
            return DeviceTracker.connected_text
        return self.device.get("ap_name") or DeviceTracker.connected_text

    @property
    def ip_address(self) -> str:
        """Return the ip address of the client."""
        return self.device.get("ip")

    @property
    def icon(self) -> str:
        if self.is_wired:
            return "mdi:lan-connect" if self.is_connected else "mdi:lan-disconnect"

        """Return device icon."""
        return "mdi:access-point-network" if self.is_connected else "mdi:access-point-network-off"

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {
            'hostname': self.hostname,
            'ip_address': self.ip_address,
            'mac_address': self.mac_address,
        }

    @property
    def entity_registry_enabled_default(self) -> bool:
        return True

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self.device = self.coordinator.status['hosts_dict'].get(self.mac, {})
        self.async_write_ha_state()
