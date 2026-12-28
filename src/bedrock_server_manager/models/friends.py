"""Fork player-directory invitation and deletion HTTP contracts."""

from pydantic import Field, field_validator

from .common import APIRequest, PartialResponse, ServerName


class AddFriendPayload(APIRequest):
    name: str = Field(min_length=1, max_length=80)
    server_names: list[ServerName] = Field(default_factory=list, max_length=100)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if (
            not value
            or any(c in value for c in ":,")
            or any(ord(c) < 32 for c in value)
        ):
            raise ValueError("Enter a valid gamertag without commas or colons.")
        return value


class DeleteFriendPayload(APIRequest):
    name: str = Field(min_length=1, max_length=80)
    xuid: str = Field(max_length=20)
    remove_access: bool = True


class FriendResult(PartialResponse):
    completed_servers: list[str] = Field(default_factory=list)
    failed_servers: list[str] = Field(default_factory=list)
