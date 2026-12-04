# farm.py

import asyncio
from datetime import timedelta
import re

import discord
from discord import utils
from discord.ext import bridge, commands

from cache import messages
from cache import users as users_cache
from database import errors, reminders, tracking, users
from resources import emojis, exceptions, functions, regex, settings


class FarmCog(commands.Cog):
    """Cog that contains the farm detection commands"""
    def __init__(self, bot: bridge.AutoShardedBot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message_edit(self, message_before: discord.Message, message_after: discord.Message) -> None:
        """Runs when a message is edited in a channel."""
        if message_after.author.id not in [settings.EPIC_RPG_ID, settings.TESTY_ID]: return
        if message_before.pinned != message_after.pinned: return
        embed_data_before = await functions.parse_embed(message_before)
        embed_data_after = await functions.parse_embed(message_after)
        if (message_before.content == message_after.content and embed_data_before == embed_data_after
            and message_before.components == message_after.components): return
        row: discord.Component
        for row in message_after.components:
            if isinstance(row, discord.ActionRow):
                for component in row.children:
                    if isinstance(component, (discord.Button, discord.SelectMenu)):
                        if component.disabled:
                            return
        await self.on_message(message_after)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        """Runs when a message is sent in a channel."""
        if message.author.id not in [settings.EPIC_RPG_ID, settings.TESTY_ID]: return

        if message.embeds:
            embed: discord.Embed = message.embeds[0]
            message_author = message_title = icon_url = ''
            if embed.author is not None:
                message_author = str(embed.author.name)
                icon_url = embed.author.icon_url
            if embed.title is not None: message_title = str(embed.title)

            # Farm cooldown
            search_strings = [
                'you have farmed already', #English
                'ya cultivaste recientemente', #Spanish
                'você plantou recentemente', #Portuguese
            ]
            if any(search_string in message_title.lower() for search_string in search_strings):
                user_id = user_name = user_command = user_command_message = None
                user = await functions.get_interaction_user(message)
                slash_command = True if user is not None else False
                if user is None:
                    user_id_match = re.search(regex.USER_ID_FROM_ICON_URL, icon_url)
                    if user_id_match:
                        user_id = int(user_id_match.group(1))
                        user = await users_cache.get_or_fetch_user_by_id(self.bot, user_id)
                    if user is None:
                        user_name_match = re.search(regex.USERNAME_FROM_EMBED_AUTHOR, message_author)
                        if user_name_match:
                            user_name = user_name_match.group(1)
                        if user_name_match is None:
                            await functions.add_warning_reaction(message)
                            await errors.log_error('User not found in farm cooldown message.', message)
                            return
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_FARM,
                                                    user=user, user_name=user_name)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the farm cooldown message.', message)
                        return
                    if user is None: user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_farm.enabled: return
                if not user_settings.area_20_cooldowns_enabled and user_settings.current_area == 20: return
                if not slash_command:
                    last_farm_seed = None
                    if 'carrot' in user_command_message.content.lower():
                        last_farm_seed = 'carrot'
                    elif 'bread' in user_command_message.content.lower():
                        last_farm_seed = 'bread'
                    elif 'potato' in user_command_message.content.lower():
                        last_farm_seed = 'potato'
                    await user_settings.update(last_farm_seed=last_farm_seed)
                user_command = await functions.get_farm_command(user_settings)
                timestring_match = await functions.get_match_from_patterns(regex.PATTERNS_COOLDOWN_TIMESTRING,
                                                                           message_title)
                if not timestring_match:
                    await functions.add_warning_reaction(message)
                    await errors.log_error('Timestring not found in farm cooldown message.', message)
                    return
                timestring = timestring_match.group(1)
                time_left = await functions.calculate_time_left_from_timestring(message, timestring)
                if time_left < timedelta(0): return
                activity: str = 'farm'
                if user_settings.multiplier_management_enabled:
                    await user_settings.update_multiplier(activity, time_left)
                reminder_message = user_settings.alert_farm.message.replace('{command}', user_command)
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, activity, time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)

        if not message.embeds:
            message_content = ''
            for line in message.content.split('\n'):
                if not re.match(r'\bcard\b', message.content):
                    message_content = f'{message_content}\n{line}'
            message_content = message_content.strip()
            # Farm
            search_strings = [
               'seed in the ground...', #English
               'en el suelo...', #Spanish
               'no solo...', #Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user_name = last_farm_seed = user_command_message = None
                user = await functions.get_interaction_user(message)
                slash_command = True if user is not None else False
                if user is None:
                    search_patterns = [
                        r"^\*\*(.+?)\*\* plant", #English, Spanish, Portuguese
                    ]
                    user_name_match = await functions.get_match_from_patterns(search_patterns, message_content)
                    if user_name_match:
                        user_name = user_name_match.group(1)
                        user_command_message = (
                            await messages.find_message(message.channel.id, regex.COMMAND_FARM,
                                                        user_name=user_name)
                        )
                    if not user_name_match or user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('User not found for farm message.', message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled: return
                current_time = utils.utcnow()
                if user_settings.tracking_enabled:
                    await tracking.insert_log_entry(user.id, 'farm', current_time)
                updated_settings = {}
                seed_used_type_match = re.search(r':\d+>(.+?)seed', message_content.lower())
                seed_used_type = seed_used_type_match.group(1).strip()
                if seed_used_type != '':
                    seed_used_count = getattr(user_settings.inventory, f'seed_{seed_used_type}') - 1
                    if seed_used_count < 0: seed_used_count = 0
                    updated_settings[f'inventory_seed_{seed_used_type}'] = seed_used_count
                search_strings_excluded = [
                    'no crop has grown', #English
                    'no crop has grown', #TODO: Spanish
                    'no crop has grown', #TODO: Portuguese
                ]
                if all(search_string not in message_content.lower() for search_string in search_strings_excluded):
                    crop_match = re.search(r'^([0-9,]+) <.+> (.+?) ', message_content.lower(), re.MULTILINE)
                    if crop_match is None:
                        search_patterns = [
                            r'give you ([0-9,]+) <.+> (.+?), ', #English, TOP
                            r'regalarte ([0-9,]+) <.+> (.+?), ', #Spanish, TOP
                            r'give you ([0-9,]+) <.+> (.+?), ', #TODO: Portuguese, TOP
                        ]
                        crop_match = await functions.get_match_from_patterns(search_patterns, message_content)
                    crop_type = crop_match.group(2)
                    crop_count = getattr(user_settings.inventory, crop_type.lower())
                    crop_count += int(crop_match.group(1).replace(',',''))
                    updated_settings[f'inventory_{crop_type}'] = crop_count
                    search_patterns = [
                        r'also got (\d+?) \*\*(?:.+?) (.+?) ', #English
                        r'también consiguió (\d+?) \*\*(?:.+?) (.+?) ', #Spanish
                        r'também conseguiu(\d+?) \*\*(?:.+?) (.+?) ', #Portuguese
                    ]
                    seed_returned_match = await functions.get_match_from_patterns(search_patterns, message_content)
                    if seed_returned_match:
                        seed_returned_count = int(seed_returned_match.group(1))
                        seed_returned_type = seed_returned_match.group(2).lower()
                        if f'inventory_seed_{seed_returned_type}' in updated_settings:
                            updated_settings[f'inventory_seed_{seed_returned_type}'] += seed_returned_count
                        else:
                            seed_returned_count = (
                                getattr(user_settings.inventory, f'seed_{seed_returned_type}') + seed_returned_count
                            )
                            updated_settings[f'inventory_seed_{seed_returned_type}'] = seed_returned_count
                if updated_settings: await user_settings.update(**updated_settings)
                if not user_settings.alert_farm.enabled: return
                search_strings = [
                    '{} in the ground', #English
                    '{} en el suelo', #Spanish
                    '{} no solo', #Portuguese
                ]
                if any(search_string.format('bread seed') in message_content.lower() for search_string in search_strings):
                    last_farm_seed = 'bread'
                elif any(search_string.format('carrot seed') in message_content.lower() for search_string in search_strings):
                    last_farm_seed = 'carrot'
                elif any(search_string.format('potato seed') in message_content.lower() for search_string in search_strings):
                    last_farm_seed = 'potato'
                await user_settings.update(last_farm_seed=last_farm_seed)
                user_command = await functions.get_farm_command(user_settings)
                time_left = await functions.calculate_time_left_from_cooldown(message, user_settings, 'farm')
                if time_left < timedelta(0): return
                reminder_message = user_settings.alert_farm.message.replace('{command}', user_command)
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, 'farm', time_left,
                                                         message.channel.id, reminder_message)
                )
                asyncio.ensure_future(functions.call_ready_command(self.bot, message, user, user_settings, 'farm'))
                await functions.add_reminder_reaction(message, reminder, user_settings)
                search_strings = [
                    'also got', #English
                    'también consiguió', #Spanish
                    'também conseguiu', #Portuguese
                ]
                if any(search_string in message_content.lower() for search_string in search_strings):
                    if 'potato seed**' in message_content.lower():
                        if user_settings.reactions_enabled: await message.add_reaction(emojis.SEED_POTATO)
                    elif 'carrot seed**' in message_content.lower():
                        if user_settings.reactions_enabled: await message.add_reaction(emojis.SEED_CARROT)
                    elif 'bread seed**' in message_content.lower():
                        if user_settings.reactions_enabled: await message.add_reaction(emojis.SEED_BREAD)

            # Farm event non-slash (always English)
            if ('hits the floor with the' in message_content.lower()
                or 'is about to plant another seed' in message_content.lower()):
                interaction = await functions.get_interaction(message)
                if interaction is None:
                    user_name = user_command = user_command_message = None
                    user_name_match = re.search(regex.NAME_FROM_MESSAGE, message_content)
                    if user_name_match:
                        user_name = user_name_match.group(1)
                        user_command_message = (
                            await messages.find_message(message.channel.id, regex.COMMAND_FARM,
                                                        user_name=user_name)
                        )
                    if not user_name_match or user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('User not found in farm event non-slash message.', message)
                        return
                    user = user_command_message.author
                    try:
                        user_settings: users.User = await users.get_user(user.id)
                    except exceptions.FirstTimeUserError:
                        return
                    if not user_settings.bot_enabled: return
                    if user_settings.tracking_enabled:
                        await tracking.insert_log_entry(user.id, 'farm', utils.utcnow())
                    if not user_settings.alert_farm.enabled: return
                    user_command = await functions.get_slash_command(user_settings, 'farm')
                    last_farm_seed = None
                    if 'bread' in user_command_message.content.lower():
                        last_farm_seed = 'bread'
                    elif 'carrot' in user_command_message.content.lower():
                        last_farm_seed = 'carrot'
                    elif 'potato' in user_command_message.content.lower():
                        last_farm_seed = 'potato'
                    await user_settings.update(last_farm_seed=last_farm_seed)
                    user_command = await functions.get_farm_command(user_settings)
                    time_left = await functions.calculate_time_left_from_cooldown(message, user_settings, 'farm')
                    if time_left < timedelta(0): return
                    reminder_message = user_settings.alert_farm.message.replace('{command}', user_command)
                    user_name = user.global_name if user.global_name is not None else user.name
                    reminder: reminders.Reminder = (
                        await reminders.insert_user_reminder(user.id, user_name, 'farm', time_left,
                                                            message.channel.id, reminder_message)
                    )
                    asyncio.ensure_future(functions.call_ready_command(self.bot, message, user, user_settings, 'farm'))
                    await functions.add_reminder_reaction(message, reminder, user_settings)

            # Farm event slash (all languages)
            if  (('<:seed' in message_content.lower() and '!!' in message_content.lower())
                 or ':crossed_swords:' in message_content.lower() or '⚔️' in message_content.lower()
                 or ':sweat_drops:' in message_content.lower() or '💦' in message_content.lower()):
                user_name = user_command = None
                interaction = await functions.get_interaction(message)
                if interaction is not None:
                    if interaction.name != 'farm': return
                    user = interaction.user
                    try:
                        user_settings: users.User = await users.get_user(user.id)
                    except exceptions.FirstTimeUserError:
                        return
                    if not user_settings.bot_enabled: return
                    user_command = await functions.get_slash_command(user_settings, 'farm')
                    if user_settings.tracking_enabled:
                        await tracking.insert_log_entry(user.id, 'farm', utils.utcnow())
                    if not user_settings.alert_farm.enabled: return
                    time_left = await functions.calculate_time_left_from_cooldown(message, user_settings, 'farm')
                    if time_left < timedelta(0): return
                    user_command = await functions.get_farm_command(user_settings)
                    reminder_message = user_settings.alert_farm.message.replace('{command}', user_command)
                    user_name = user.global_name if user.global_name is not None else user.name
                    reminder: reminders.Reminder = (
                        await reminders.insert_user_reminder(user.id, user_name, 'farm', time_left,
                                                            message.channel.id, reminder_message)
                    )
                    asyncio.ensure_future(functions.call_ready_command(self.bot, message, user, user_settings, 'farm'))
                    await functions.add_reminder_reaction(message, reminder, user_settings)


# Initialization
def setup(bot: bridge.AutoShardedBot):
    bot.add_cog(FarmCog(bot))