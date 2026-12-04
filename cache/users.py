# users.py
"""Contains the user cache and access to it. Cache is populated by cogs.cache and this module."""

from datetime import datetime, timedelta
from typing import NamedTuple

import discord
from discord import utils
from discord.ext import bridge

_USER_CACHE = {}

# Containers
class UserCacheEntry(NamedTuple):
    """Object that summarizes all user settings for a specific alert"""
    cached_at: datetime
    user: discord.User | discord.Member    


async def get_user_by_id(user_id: int) -> discord.User | discord.Member | None:
    """Returns the user with the user id if it's in the cache. If the user is not in the cache, None is returned.

    Arguments
    ---------
    user_id: ID of the user to return

    Returns
    -------
    The found user. Returns None if the user is not in the cache.
    """
    user = None
    cached_user_entry = _USER_CACHE.get(user_id, None)
    if cached_user_entry:
        user = cached_user_entry.user
    return user


def get_user_by_id_non_async(user_id: int) -> discord.User | discord.Member | None:
    """Returns the user with the user id if it's in the cache. If the user is not in the cache, None is returned.

    Arguments
    ---------
    user_id: ID of the user to return

    Returns
    -------
    The found user. Returns None if the user is not in the cache.
    """
    user = None
    cached_user_entry = _USER_CACHE.get(user_id, None)
    if cached_user_entry:
        user = cached_user_entry.user
    return user


async def get_user_by_name(user_name: str) -> discord.User | discord.Member | None:
    """Returns the user with the user name if it's in the cache. If the user is not in the cache, None is returned.

    Arguments
    ---------
    user_name: User name (NOT global, nick or display name) of the user to return.

    Returns
    -------
    The found user. Returns None if the user is not in the cache.
    """
    for user_id, cached_user_entry in _USER_CACHE.items():
        if user_name.lower() == cached_user_entry.user.name:
            return cached_user_entry.user
    return None


async def get_or_fetch_user_by_id(bot: bridge.AutoShardedBot, user_id: int) -> discord.User | discord.Member | None:
    """Looks for the the user with the user id in the cache. If the user is not in the cache, the user is fetched with
    an API call and stored to the cache.
    Returns None if no user was returned by the API.

    Arguments
    ---------
    user_id: ID of the user to return

    Returns
    -------
    The found user. Returns None if the API call was successful but no user with the ID was found.

    Raises
    ------
    HTTPException if there was an error during the API call.
    """
    user = None
    cached_user_entry = _USER_CACHE.get(user_id, None)
    if cached_user_entry:
        user = cached_user_entry.user
    else:
        try:
            user = await bot.fetch_user(user_id)
            await store_user(user)
        except discord.NotFound:
            return None
    return user


async def get_or_fetch_user_by_name(guild: discord.Guild, user_name: str) -> discord.User | discord.Member | None:
    """Looks for the the user with the user name in the cache. If the user is not in the cache, the user is fetched with
    an API call and stored to the cache.
    Returns None if no user with that name was returned by the API.

    Arguments
    ---------
    user_id: ID of the user to return

    Returns
    -------
    The found user. Returns None if the API call was successful but no user with the ID was found.

    Raises
    ------
    HTTPException if there was an error during the API call.
    """
    user = None
    for user_id, cached_user_entry in _USER_CACHE.items():
        if user_name.lower() == cached_user_entry.user.name:
            user = cached_user_entry.user
    if not user:
        discord_members = await guild.search_members(user_name, limit=5)
        if discord_members:
            for member in discord_members:
                if member.name == user_name:
                    user = member
                    await store_user(member)
    return user


async def store_user(user: discord.User | discord.Member) -> None:
    """Adds a user to the user cache.

    Arguments
    ---------
    user: User or Member object

    Returns
    -------
    The cached user object.
    """
    cached_user_entry = UserCacheEntry(
        cached_at = utils.utcnow(),
        user = user,
    )
    _USER_CACHE[user.id] = cached_user_entry
    pass


async def delete_old_users(timespan: timedelta) -> None:
    """Deletes users older than the specified timeframe.

    Returns
    -------
    None
    """
    current_time = utils.utcnow()
    user_ids_to_delete = []
    for user_id, cached_user_entry in _USER_CACHE.items():
        if cached_user_entry.cached_at < (current_time - timespan):
            user_ids_to_delete.append(user_id)

    for user_id in user_ids_to_delete:
        del _USER_CACHE[user_id]