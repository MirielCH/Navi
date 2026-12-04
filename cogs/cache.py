# cache.py
"""Collects messages and users for the local cache"""

import discord
from discord.ext import bridge, commands

from cache import messages, users
from resources import functions, settings

class CacheCog(commands.Cog):
    """Cog that contains the cache commands"""
    def __init__(self, bot: bridge.AutoShardedBot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        """Runs when a message is sent in a channel."""
        if message.author.bot and message.author.id not in (settings.EPIC_RPG_ID, settings.TESTY_ID): return
        if message.embeds or message.content is None: return
        correct_mention = False
        search_strings = [
            f'are you sure you want to enter', # Dungeon start message, English
            f'están seguros que quieren entrar', # Dungeon start message, Spanish
            f'tem certeza que quer entrar', # Dungeon start message, Portuguese
        ]
        if any(search_string in message.content.lower() for search_string in search_strings):
            await messages.store_message(message)
            return
        if message.content.lower().startswith(('rpg ', 'testy ')):
            await messages.store_message(message)
            await users.store_user(message.author)
            return
        if message.mentions:
            for mentioned_user in message.mentions:
                if mentioned_user.id == settings.EPIC_RPG_ID:
                    correct_mention = True
                    break
            if correct_mention:
                await messages.store_message(message)
                await users.store_user(message.author)
        if message.author.bot:
            interaction_user = await functions.get_interaction_user(message)
            if interaction_user is not None:
                await users.store_user(message.author)

# Initialization
def setup(bot: bridge.AutoShardedBot):
    bot.add_cog(CacheCog(bot))