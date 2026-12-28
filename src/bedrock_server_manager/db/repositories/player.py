"""
Repository for managing Player database entity operations.
"""

from hashlib import sha256
from typing import Dict, List

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from ...error import UserInputError
from ..models import ForgottenPlayer, Player


class PlayerRepository:
    """Handle database persistence for Minecraft players."""

    async def get_all_players(self, session: AsyncSession) -> List[Dict[str, str]]:
        """Return all known players as a list of dicts with 'name' and 'xuid' keys."""
        result = await session.execute(select(Player))
        players = result.scalars().all()
        return [{"name": str(p.player_name), "xuid": p.xuid or ""} for p in players]

    async def add_pending_player(self, session: AsyncSession, name: str) -> bool:
        """Register a gamertag without inventing an Xbox identity."""
        result = await session.execute(
            select(Player).where(func.lower(Player.player_name) == name.lower())
        )
        if result.scalars().first() is not None:
            return False
        session.add(Player(player_name=name, xuid=None))
        return True

    async def delete_player(self, session: AsyncSession, name: str, xuid: str) -> bool:
        """Delete only the selected identity, not another player with a reused name."""
        query = select(Player).where(Player.player_name == name)
        query = (
            query.where(Player.xuid == xuid)
            if xuid
            else query.where(Player.xuid.is_(None))
        )
        result = await session.execute(query)
        player = result.scalars().first()
        if player is None:
            return False
        await session.delete(player)
        if xuid:
            digest = sha256(xuid.encode("utf-8")).hexdigest()
            if await session.get(ForgottenPlayer, digest) is None:
                session.add(ForgottenPlayer(xuid_digest=digest))
        return True

    async def save_players(
        self,
        session: AsyncSession,
        players_data: List[Dict[str, str]],
        *,
        from_history: bool = False,
    ) -> int:
        """Save or updates player records in the database."""
        if not isinstance(players_data, list):
            raise UserInputError("players_data must be a list.")

        updated_count = 0
        added_count = 0
        for p_data in players_data:
            if not (
                isinstance(p_data, dict)
                and "name" in p_data
                and "xuid" in p_data
                and isinstance(p_data["name"], str)
                and p_data["name"]
                and isinstance(p_data["xuid"], str)
                and p_data["xuid"]
            ):
                raise UserInputError(f"Invalid player entry format: {p_data}")

            xuid = p_data["xuid"]
            marker = await session.get(
                ForgottenPlayer, sha256(xuid.encode("utf-8")).hexdigest()
            )
            if marker is not None:
                if from_history:
                    continue
                await session.delete(marker)
            result = await session.execute(select(Player).filter_by(xuid=xuid))
            player = result.scalars().first()
            pending_result = await session.execute(
                select(Player).where(
                    Player.xuid.is_(None),
                    func.lower(Player.player_name) == p_data["name"].lower(),
                )
            )
            pending = pending_result.scalars().first()
            if player is None and pending is not None:
                pending.player_name = p_data["name"]
                pending.xuid = xuid
                updated_count += 1
                continue
            if player is not None and pending is not None:
                await session.delete(pending)
                await session.flush()
            if player:
                if (
                    player.player_name != p_data["name"]
                    or player.xuid != p_data["xuid"]
                ):
                    player.player_name = p_data["name"]
                    player.xuid = p_data["xuid"]
                    updated_count += 1
            else:
                player = Player(
                    player_name=p_data["name"],
                    xuid=p_data["xuid"],
                )
                session.add(player)
                added_count += 1

        return added_count + updated_count
