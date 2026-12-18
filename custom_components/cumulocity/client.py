"""Async Cumulocity REST client."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import PARAMETER_CONTEXTS

_LOGGER = logging.getLogger(__name__)

MEASUREMENT_COLLECTION = "application/vnd.com.nsn.cumulocity.measurementcollection+json"
JSON = "application/json"


class CumulocityError(Exception):
    """Base error. Request failed and retrying will not help."""


class CumulocityNotFoundError(CumulocityError):
    """A referenced object, such as a device, does not exist (HTTP 404)."""


class CumulocityPermissionError(CumulocityError):
    """The user lacks a role for the request (HTTP 403)."""


class CumulocityAuthError(CumulocityError):
    """Credentials were rejected."""


class CumulocityConnectionError(CumulocityError):
    """The tenant could not be reached, or returned a server error. Retry later."""


class CumulocityClient:
    """Minimal client for the Cumulocity REST API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        tenant: str,
        username: str,
        password: str,
    ) -> None:
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._auth = aiohttp.BasicAuth(f"{tenant}/{username}", password)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        content_type: str = JSON,
        params: dict[str, str] | None = None,
        allow_404: bool = False,
        data: Any = None,
    ) -> dict[str, Any] | None:
        headers = {"Accept": JSON}
        if json is not None:
            headers["Content-Type"] = content_type
        try:
            async with self._session.request(
                method,
                f"{self._base_url}{path}",
                json=json,
                data=data,
                headers=headers,
                params=params,
                auth=self._auth,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                if resp.status == 401:
                    raise CumulocityAuthError("Invalid credentials")
                if allow_404 and resp.status == 404:
                    return None
                if resp.status == 404:
                    raise CumulocityNotFoundError(f"HTTP 404 from {path}")
                if resp.status in (408, 429) or resp.status >= 500:
                    raise CumulocityConnectionError(f"HTTP {resp.status} from {path}")
                if resp.status == 403:
                    raise CumulocityPermissionError(f"HTTP 403 from {path}")
                if resp.status >= 400:
                    body = (await resp.text())[:300]
                    raise CumulocityError(f"HTTP {resp.status} from {path}: {body}")
                if resp.status == 204 or resp.content_length == 0:
                    return {}
                try:
                    return await resp.json(content_type=None)
                except (aiohttp.ContentTypeError, ValueError):
                    return {}
        except (TimeoutError, aiohttp.ClientError) as err:
            raise CumulocityConnectionError(str(err) or type(err).__name__) from err

    async def validate(self) -> str:
        """Check credentials and return the tenant ID."""
        data = await self._request("GET", "/tenant/currentTenant")
        return (data or {}).get("name", "")

    async def find_by_external_id(self, ext_type: str, ext_id: str) -> str | None:
        """Return the managed object ID for an external ID, or None."""
        data = await self._request(
            "GET",
            f"/identity/externalIds/{quote(ext_type, safe='')}/{quote(ext_id, safe='')}",
            allow_404=True,
        )
        if not data:
            return None
        return data["managedObject"]["id"]

    async def exists(self, mo_id: str) -> bool:
        """Return True if the managed object exists."""
        data = await self._request(
            "GET", f"/inventory/managedObjects/{mo_id}", allow_404=True,
            params={"withChildren": "false"},
        )
        return data is not None

    async def create_device(self, body: dict[str, Any]) -> str:
        """Create a managed object and return its ID."""
        data = await self._request("POST", "/inventory/managedObjects", json=body)
        return data["id"]  # type: ignore[index]

    async def delete_device(self, mo_id: str) -> None:
        """Delete a managed object. A missing object counts as deleted."""
        try:
            await self._request("DELETE", f"/inventory/managedObjects/{mo_id}")
        except CumulocityNotFoundError:
            pass

    async def add_external_id(self, mo_id: str, ext_type: str, ext_id: str) -> None:
        """Attach an external ID to a managed object."""
        await self._request(
            "POST",
            f"/identity/globalIds/{mo_id}/externalIds",
            json={"type": ext_type, "externalId": ext_id},
        )

    async def update_managed_object(self, mo_id: str, body: dict[str, Any]) -> None:
        """Merge fields into a managed object."""
        await self._request("PUT", f"/inventory/managedObjects/{mo_id}", json=body)

    async def create_measurements(self, measurements: list[dict[str, Any]]) -> None:
        """Create measurements in bulk."""
        await self._request(
            "POST",
            "/measurement/measurements",
            json={"measurements": measurements},
            content_type=MEASUREMENT_COLLECTION,
        )

    async def create_event(self, event: dict[str, Any]) -> str | None:
        """Create an event and return its ID."""
        data = await self._request("POST", "/event/events", json=event)
        return (data or {}).get("id")

    async def delete_event(self, event_id: str) -> None:
        """Delete an event. A missing event counts as deleted."""
        try:
            await self._request("DELETE", f"/event/events/{event_id}")
        except CumulocityNotFoundError:
            pass

    async def upload_event_binary(
        self, event_id: str, content: bytes, content_type: str, filename: str
    ) -> None:
        """Attach a file to an event."""
        form = aiohttp.FormData()
        form.add_field("file", content, filename=filename, content_type=content_type)
        await self._request("POST", f"/event/events/{event_id}/binaries", data=form)

    async def create_alarm(self, alarm: dict[str, Any]) -> None:
        """Raise an alarm. Cumulocity de-duplicates active alarms by source and type."""
        await self._request("POST", "/alarm/alarms", json=alarm)

    async def clear_alarms(self, source_id: str, alarm_type: str) -> None:
        """Clear active alarms of a type on a device."""
        await self._request(
            "PUT",
            "/alarm/alarms",
            json={"status": "CLEARED"},
            params={"source": source_id, "type": alarm_type, "status": "ACTIVE"},
        )

    async def list_operations(self, status: str, fragment_type: str) -> list[dict[str, Any]]:
        """Return up to 100 operations with a status that carry a fragment."""
        data = await self._request(
            "GET",
            "/devicecontrol/operations",
            params={"status": status, "fragmentType": fragment_type, "pageSize": "100"},
        )
        return (data or {}).get("operations", [])

    async def update_operation(
        self,
        operation_id: str,
        status: str,
        failure_reason: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """Set the status of an operation, optionally with extra fragments."""
        body: dict[str, Any] = {"status": status, **(extra or {})}
        if failure_reason:
            body["failureReason"] = failure_reason[:500]
        await self._request("PUT", f"/devicecontrol/operations/{operation_id}", json=body)

    # Digital Twin Manager: Properties Library. Needs the dtm microservice.

    async def list_property_definitions(self, prefix: str) -> dict[str, Any]:
        """Return identifier -> jsonSchema of the definitions whose identifier has a prefix."""
        found: dict[str, Any] = {}
        page = 1
        while True:
            data = await self._request(
                "GET",
                "/service/dtm/definitions/properties",
                params={"pageSize": "500", "currentPage": str(page)},
            )
            for item in (data or {}).get("definitions", []):
                identifier = item.get("identifier", "")
                if identifier.startswith(prefix):
                    found[identifier] = item.get("jsonSchema")
            pages = ((data or {}).get("statistics") or {}).get("totalPages") or 1
            if page >= pages:
                return found
            page += 1

    async def save_property_definition(
        self, identifier: str, schema: dict[str, Any], exists: bool
    ) -> None:
        """Create a definition, or replace it if it exists. Editable parameters need 'operation'."""
        body = {"identifier": identifier, "contexts": PARAMETER_CONTEXTS, "jsonSchema": schema}
        if exists:
            await self._request(
                "PUT",
                f"/service/dtm/definitions/properties/{quote(identifier, safe='')}",
                json=body,
                params={"contexts": ",".join(PARAMETER_CONTEXTS)},
            )
        else:
            await self._request("POST", "/service/dtm/definitions/properties", json=body)

    async def delete_property_definition(self, identifier: str) -> None:
        """Delete a definition (needs all its contexts). A missing one counts as deleted."""
        try:
            await self._request(
                "DELETE",
                f"/service/dtm/definitions/properties/{quote(identifier, safe='')}",
                params={"contexts": ",".join(PARAMETER_CONTEXTS)},
            )
        except CumulocityNotFoundError:
            pass
