from __future__ import annotations

from typing import TYPE_CHECKING

import pydantic

from aplos._exceptions import APIStatusError
from aplos._resources._base import AsyncResource, SyncResource
from aplos.models import PartnerVerification

if TYPE_CHECKING:
    from aplos._base_client import Result

_PATH = "partners/verify"
_KEY = "partner_verification"


def _params(account_id: str) -> dict[str, str]:
    # The docs list the parameter as "api-client-id: [ACCOUNT ID]".
    return {"api-client-id": account_id}


def _verification_from_error(error: APIStatusError) -> PartnerVerification | None:
    """An unauthorized verification is an error response that still carries the result."""
    body = error.body
    data = body.get("data") if isinstance(body, dict) else None
    raw = data.get(_KEY) if isinstance(data, dict) else None
    if raw is None:
        return None
    try:
        return PartnerVerification.model_validate(raw)
    except pydantic.ValidationError:
        return None


def _from_result(result: Result) -> PartnerVerification:
    return result.one(PartnerVerification, key=_KEY, list_key=_KEY)


class Partners(SyncResource):
    """Endpoints for Aplos integration partners."""

    def verify(self, account_id: str) -> PartnerVerification:
        """Check whether this client is authorized to access the Aplos account ``account_id``.

        Returns a result with ``authorized=False`` rather than raising when it is not.
        """
        client = self._client.with_options(account_id=account_id)
        try:
            result = client._request("GET", _PATH, params=_params(account_id))
        except APIStatusError as error:
            verification = _verification_from_error(error)
            if verification is None:
                raise
            return verification
        return _from_result(result)


class AsyncPartners(AsyncResource):
    """Endpoints for Aplos integration partners."""

    async def verify(self, account_id: str) -> PartnerVerification:
        """Check whether this client is authorized to access the Aplos account ``account_id``.

        Returns a result with ``authorized=False`` rather than raising when it is not.
        """
        client = self._client.with_options(account_id=account_id)
        try:
            result = await client._request("GET", _PATH, params=_params(account_id))
        except APIStatusError as error:
            verification = _verification_from_error(error)
            if verification is None:
                raise
            return verification
        return _from_result(result)
