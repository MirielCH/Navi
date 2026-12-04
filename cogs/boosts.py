# boosts.py

from datetime import timedelta
import re

import discord
from discord import utils
from discord.ext import bridge, commands

from cache import messages
from cache import users as users_cache
from database import errors, reminders, users
from resources import emojis, exceptions, functions, regex, settings, strings


class BoostsCog(commands.Cog):
    """Cog that contains the boost detection commands"""
    def __init__(self, bot: bridge.AutoShardedBot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message_edit(self, message_before: discord.Message, message_after: discord.Message) -> None:
        """Runs when a message is edited in a channel."""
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
            embed_author = embed_title = icon_url = embed_description = ''
            if embed.author is not None:
                embed_author = str(embed.author.name)
                icon_url = embed.author.icon_url
            if embed.title is not None: embed_title = str(embed.title)
            if embed.description is not None: embed_description = str(embed.description)
            embed_potion_fields = ''
            if embed.fields:
                embed_potion_fields = embed.fields[0].value
                if len(embed.fields) > 1:
                    if embed.fields[1].name == '':
                        embed_potion_fields = f'{embed_potion_fields}\n{embed.fields[1].value}'

            # Boosts cooldowns
            search_strings = [
                'these are your active boosts', #English
                'estos son tus boosts activos', #Spanish
                'estes são seus boosts ativos', #Portuguese
            ]
            if (any(search_string in embed_description.lower() for search_string in search_strings)):
                user_id = user_name = user_command_message = None
                potion_dragon_breath_active = round_card_active = potion_flask_active = False
                embed_users = []
                interaction_user = await functions.get_interaction_user(message)
                if interaction_user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_BOOSTS)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        return
                    interaction_user = user_command_message.author
                user_id_match = re.search(regex.USER_ID_FROM_ICON_URL, icon_url)
                if user_id_match:
                    user_id = int(user_id_match.group(1))
                    embed_users.append(await users_cache.get_or_fetch_user_by_id(self.bot, user_id))
                if not embed_users:
                    user_name_match = re.search(regex.USERNAME_FROM_EMBED_AUTHOR, embed_author)
                    if user_name_match:
                        user_name = user_name_match.group(1)
                        embed_users.append(await users_cache.get_or_fetch_user_by_name(message.guild, user_name))
                    if not user_name_match or not embed_users:
                        return
                if interaction_user not in embed_users: return
                try:
                    user_settings: users.User = await users.get_user(interaction_user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled: return
                all_boosts = list(strings.ACTIVITIES_BOOSTS[:])
                auto_healing_active = False
                for line in embed_potion_fields.lower().split('\n'):
                    search_strings = [
                        'none', #English
                        'ninguno', #Spanish
                        'nenhum', #Portuguese
                    ]
                    if any(search_string == embed_potion_fields.lower() for search_string in search_strings):
                        try:
                            active_reminders = await reminders.get_active_user_reminders(interaction_user.id)
                            for active_reminder in active_reminders:
                                if (active_reminder.activity in strings.ACTIVITIES_BOOSTS
                                    or active_reminder.activity in strings.BOOSTS_ALIASES):
                                    await active_reminder.delete()
                        except exceptions.NoDataFoundError:
                            pass
                        break
                    active_item_match = re.search(r' \*\*(.+?)\*\*: (.+?)$', line)
                    if not active_item_match:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Active item not found in boosts message.', message)
                        return
                    active_item_activity = active_item_match.group(1).replace(' ','-')
                    active_item_activity = strings.BOOSTS_ALIASES.get(active_item_activity, active_item_activity)
                    if active_item_activity in all_boosts: all_boosts.remove(active_item_activity)
                    if active_item_activity == 'dragon-breath-potion': potion_dragon_breath_active = True
                    if active_item_activity == 'round-card': round_card_active = True
                    if active_item_activity == 'flask-potion': potion_flask_active = True
                    if active_item_activity in ('mega-boost', 'potion-potion', 'egg-blessing'): auto_healing_active = True
                    if not user_settings.alert_boosts.enabled: continue
                    active_item_emoji = emojis.BOOSTS_EMOJIS.get(active_item_activity, '')
                    time_string = active_item_match.group(2)
                    time_left = await functions.calculate_time_left_from_timestring(message, time_string)
                    if time_left < timedelta(0): return
                    reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', active_item_emoji)
                        .replace('{boost_item}', active_item_activity.replace('-', ' '))
                        .replace('  ', ' ')
                    )
                    user_name = interaction_user.global_name if interaction_user.global_name is not None else interaction_user.name
                    reminder: reminders.Reminder = (
                        await reminders.insert_user_reminder(interaction_user.id, user_name,active_item_activity, time_left,
                                                             message.channel.id, reminder_message)
                    )
                updated_settings = {}
                if user_settings.auto_healing_active != auto_healing_active:
                    updated_settings['auto_healing_active'] = auto_healing_active
                if user_settings.round_card_active != round_card_active:
                    updated_settings['round_card_active'] = round_card_active
                if user_settings.potion_flask_active != potion_flask_active:
                    updated_settings['potion_flask_active'] = potion_flask_active
                if user_settings.potion_dragon_breath_active != potion_dragon_breath_active:
                    updated_settings['potion_dragon_breath_active'] = potion_dragon_breath_active
                if updated_settings:
                    await user_settings.update(**updated_settings)
                if not user_settings.alert_boosts.enabled: return
                for activity in all_boosts:
                    try:
                        active_reminder = await reminders.get_user_reminder(interaction_user.id, activity)
                        await active_reminder.delete()
                    except exceptions.NoDataFoundError:
                        continue
                if user_settings.reactions_enabled and user_settings.alert_boosts.enabled:
                    await message.add_reaction(emojis.NAVI)

            # Tell user whether time potion is active on time travel
            search_strings_author = [
                "— super time travel", #All languages
                "— time jump", #All languages
                "— time travel", #All languages
            ]
            search_strings_description = [
                "are you sure", #English
                "are you sure", #TODO: Spanish
                "are you sure", #TODO: Portuguese
            ]
            if (any(search_string in embed_author.lower() for search_string in search_strings_author)
                and any(search_string in embed_description.lower() for search_string in search_strings_description)):
                user = await functions.get_interaction_user(message)
                if user is None:
                    user_id_match = re.search(regex.USER_ID_FROM_ICON_URL, icon_url)
                    if user_id_match:
                        user_id = int(user_id_match.group(1))
                        user = await users_cache.get_or_fetch_user_by_id(self.bot, user_id)
                    if user is None:
                        user_name_match = re.search(regex.USERNAME_FROM_EMBED_AUTHOR, embed_author)
                        if user_name_match:
                            user_name = user_name_match.group(1)
                            user_command_message = (
                                await messages.find_message(message.channel.id, regex.COMMAND_TIME_TRAVEL,
                                                            user_name=user_name)
                            )
                        if not user_name_match or user_command_message is None:
                            await functions.add_warning_reaction(message)
                            return
                        user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if (not user_settings.bot_enabled or not user_settings.alert_boosts.enabled
                    or not user_settings.time_potion_warning_enabled): return
                try:
                    time_potion_reminder = await reminders.get_user_reminder(user.id, 'time-potion')
                except exceptions.NoDataFoundError:
                    time_potion_reminder = None
                user_global_name = user.global_name if user.global_name is not None else user.name
                if time_potion_reminder is not None:
                    answer = f'{emojis.ENABLED} You have a {emojis.POTION_TIME} **Time potion** active.'
                else:
                    answer = f'{emojis.DISABLED} You do **NOT** have a {emojis.POTION_TIME} **Time potion** active!'
                if user_settings.dnd_mode_enabled:
                    answer = f'**{user_global_name}**, {answer}'
                else:
                    if user_settings.ping_after_message:
                        answer = f'{answer} {user.mention}'
                    else:
                        answer = f'{user.mention} {answer}'
                await message.channel.send(answer)

        if not message.embeds:
            message_content = message.content

            # Party popper
            search_strings = [
                'uses a <:partypopper', #English
                'usa el <:partypopper', #Spanish
                'uses the <:partypopper', #TODO: Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_name_match = re.search(regex.NAME_FROM_MESSAGE_START, message_content)
                    if user_name_match:
                        user_name = user_name_match.group(1)
                    else:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a user for party popper message.',
                                               message)
                        return
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_USE_PARTY_POPPER,
                                                    user_name=user_name)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the party popper message.',
                                               message)
                        return
                    if user is None: user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_boosts.enabled: return
                time_left_hours = 1
                if user_settings.user_pocket_watch_multiplier < 1: time_left_hours *= 2
                time_left = timedelta(hours=time_left_hours)
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', emojis.PARTY_POPPER)
                        .replace('{boost_item}', 'party popper')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, 'party-popper', time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)

            # Alchemy potions
            search_strings = [
                '**, you\'ve received the following boosts for', #English
                '**, you\'ve received the following boosts for', #Spanish
                '**, you\'ve received the following boosts for', #Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_ALCHEMY)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the alchemy message.',
                                               message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled: return
                item_activity_match = re.search(r'a (.+?) \*\*(.+?)\*\*, ', message_content.lower())
                timestring_match = re.search(r'for \*\*(.+?)\*\*:', message_content.lower())
                if not item_activity_match:
                    await functions.add_warning_reaction(message)
                    await errors.log_error('Couldn\'t find the item name in the alchemy message.',
                                            message)
                    return
                item_activity = item_activity_match.group(2).replace(' ','-')
                item_activity = strings.BOOSTS_ALIASES.get(item_activity, item_activity)
                if item_activity == 'dragon-breath-potion':
                    await user_settings.update(potion_dragon_breath_active=True)
                if item_activity == 'round-card':
                    await user_settings.update(round_card_active=True)
                if item_activity in ('potion-potion', 'egg-blessing', 'mega-boost'):
                    await user_settings.update(auto_healing_active=True)
                if not user_settings.alert_boosts.enabled: return
                item_emoji = emojis.BOOSTS_EMOJIS.get(item_activity, '')
                time_left = await functions.parse_timestring_to_timedelta(timestring_match.group(1).lower())
                bot_answer_time = message.edited_at if message.edited_at else message.created_at
                current_time = utils.utcnow()
                time_elapsed = current_time - bot_answer_time
                time_left -= time_elapsed
                if user_settings.eternal_boosts_tier >= 4: time_left *= 3
                if user_settings.user_pocket_watch_multiplier < 1: time_left *= 2
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', item_emoji)
                        .replace('{boost_item}', item_activity.replace('-',' '))
                        .replace('  ', ' ')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, item_activity, time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)

            # Valentine boost
            search_strings = [
                '`valentine boost` successfully bought', #English
                '`valentine boost` comprado(s)', #Spanish & Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_LOVE_BUY_VALENTINE_BOOST)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the valentine boost message.',
                                               message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_boosts.enabled: return
                time_left_hours = 1
                if user_settings.user_pocket_watch_multiplier < 1: time_left_hours *= 2
                time_left = timedelta(hours=time_left_hours)
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', '❤️')
                        .replace('{boost_item}', 'valentine boost')
                        .replace('  ', ' ')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, 'valentine-boost', time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)


            # Halloween boost
            search_strings = [
                '`halloween boost` successfully bought', #English
                '`halloween boost` comprado(s)', #Spanish & Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_HAL_BUY_HALLOWEEN_BOOST)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the hal boost message.',
                                               message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_boosts.enabled: return
                time_left_hours = 2.5
                if user_settings.user_pocket_watch_multiplier < 1: time_left_hours *= 2
                time_left = timedelta(hours=time_left_hours)
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', emojis.PUMPKIN)
                        .replace('{boost_item}', 'halloween boost')
                        .replace('  ', ' ')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, 'halloween-boost', time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)


            # Christmas boost
            search_strings = [
                '`christmas boost` successfully bought', #English
                '`christmas boost` comprado(s)', #Spanish & Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_XMAS_BUY_CHRISTMAS_BOOST)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the xmas boost message.',
                                               message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_boosts.enabled: return
                time_left_hours = 4
                if user_settings.user_pocket_watch_multiplier < 1: time_left_hours *= 2
                time_left = timedelta(hours=time_left_hours)
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', emojis.PRESENT)
                        .replace('{boost_item}', 'christmas boost')
                        .replace('  ', ' ')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, 'christmas-boost', time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)

                
            # Easter boost
            search_strings = [
                '`easter boost` successfully bought', #English
                '`easter boost` comprado(s)', #Spanish & Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_EGG_BUY_EASTER_BOOST)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the easter boost message.',
                                               message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_boosts.enabled: return
                time_left_hours = 1
                if user_settings.user_pocket_watch_multiplier < 1: time_left_hours *= 2
                time_left = timedelta(hours=time_left_hours)
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', emojis.EGG_EASTER)
                        .replace('{boost_item}', 'easter boost')
                        .replace('  ', ' ')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, 'easter-boost', time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)

                
            # Summer boost
            search_strings = [
                '`summer boost` successfully bought', #English
                '`summer boost` comprado(s)', #Spanish & Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_SMR_BUY_SUMMER_BOOST)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the summer boost message.',
                                               message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_boosts.enabled: return
                time_left_hours = 4
                if user_settings.user_pocket_watch_multiplier < 1: time_left_hours *= 2
                time_left = timedelta(hours=time_left_hours)
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', emojis.COCONUT)
                        .replace('{boost_item}', 'summer boost')
                        .replace('  ', ' ')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, 'summer-boost', time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)


            # Summer drink boost
            search_strings = [
                'received a `boost`', #English
                'received a `boost`', #TODO: Spanish
                'received a `boost`', #TODO: Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings) and 'drink' in message_content.lower():
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_SMR_USE_DRINK)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the summer drink boost message.',
                                               message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_boosts.enabled: return
                time_left_hours = 2
                if user_settings.user_pocket_watch_multiplier < 1: time_left_hours *= 2
                time_left = timedelta(hours=time_left_hours)
                if 'blue' in message_content.lower():
                    drink_color = 'blue'
                    drink_emoji = emojis.DRINK_BLUE
                elif 'green' in message_content.lower():
                    drink_color = 'green'
                    drink_emoji = emojis.DRINK_GREEN
                elif 'pink' in message_content.lower():
                    drink_color = 'pink'
                    drink_emoji = emojis.DRINK_PINK
                else:
                    drink_color = 'yellow'
                    drink_emoji = emojis.DRINK_YELLOW
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', drink_emoji)
                        .replace('{boost_item}', f'{drink_color} drink')
                        .replace('  ', ' ')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, f'{drink_color}-drink', time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)

                
            # EasteRNG boosts
            search_strings = [
                'got the **easterng boost', #English
                'got the **easterng boost', #TODO: Spanish
                'got the **easterng boost', #TODO: Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_EGG_USE_SQUARE_EGG)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the easterng boost message.',
                                               message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_boosts.enabled: return
                boost_tier_match = re.search(r'boost (.+?)\*\*', message_content.lower())
                boost_tier = boost_tier_match.group(1)
                match boost_tier:
                    case 'i':
                        time_left_hours = 4
                    case 'ii':
                        time_left_hours = 2
                    case 'iii':
                        time_left_hours = 3
                    case _:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a boost tier for the easterng boost message.',
                                               message)
                        return
                if user_settings.user_pocket_watch_multiplier < 1: time_left_hours *= 2
                time_left = timedelta(hours=time_left_hours)
                search_patterns = [
                    r'the \*\*(.+?)\*\*!', #English
                    r'the \*\*(.+?)\*\*!', #TODO: Spanish
                    r'the \*\*(.+?)\*\*!', #TODO: Portuguese
                ]
                boost_name_match = await functions.get_match_from_patterns(search_patterns, message_content.lower())
                boost_name = boost_name_match.group(1)
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', emojis.EGG_SQUARE)
                        .replace('{boost_item}', boost_name)
                        .replace('  ', ' ')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, boost_name.replace(' ', '-'), time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)

                
            # Egg blessing boost
            search_strings = [
                'has the egg blessing boost for', #English
                'has the egg blessing boost for', #TODO: Spanish
                'has the egg blessing boost for', #TODO: Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    search_patterns = [
                       r"blessed \*\*(.+?)\*\*!", #English
                       r"blessed \*\*(.+?)\*\*!", #TODO: Spanish
                       r"blessed \*\*(.+?)\*\*!", #TODO: Portuguese
                    ]
                    user_name_match = await functions.get_match_from_patterns(search_patterns, message_content.lower())
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_EGG_GOD,
                                                    user_name=user_name_match.group(1))
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the egg blessing boost message.',
                                               message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_boosts.enabled: return
                time_left_days = 30
                if user_settings.user_pocket_watch_multiplier < 1: time_left_days *= 2
                time_left = timedelta(days=time_left_days)
                boost_name_match = re.search(r'\s\*\*(.+?)\*\*!', message_content.lower())
                boost_name = boost_name_match.group(1)
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', emojis.BUNNY_GOD)
                        .replace('{boost_item}', 'egg-blessing')
                        .replace('  ', ' ')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, 'egg-blessing', time_left,
                                                         message.channel.id, reminder_message)
                )
                if not user_settings.auto_healing_active:
                    await user_settings.update(auto_healing_active=True)
                await functions.add_reminder_reaction(message, reminder, user_settings)


            # Round card
            search_strings = [
                '** eats a <:roundcard', #English
                '** eats a <:roundcard', #TODO: Spanish
                '** eats a <:roundcard', #TODO: Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_name_match = re.search(regex.NAME_FROM_MESSAGE_START, message_content)
                    if user_name_match:
                        user_name = user_name_match.group(1)
                    else:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a user for round card message.',
                                               message)
                        return
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_USE_ROUND_CARD,
                                                    user_name=user_name)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the round card message.',
                                               message)
                        return
                    if user is None: user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled: return
                await user_settings.update(round_card_active=True)
                if not user_settings.alert_boosts.enabled: return
                timestring_match = re.search(r'for \*\*(.+?)\*\*:', message_content.lower())
                time_left = await functions.parse_timestring_to_timedelta(timestring_match.group(1).lower())
                bot_answer_time = message.edited_at if message.edited_at else message.created_at
                current_time = utils.utcnow()
                time_elapsed = current_time - bot_answer_time
                time_left -= time_elapsed
                if user_settings.user_pocket_watch_multiplier < 1: time_left *= 2
                await reminders.reduce_reminder_time_percentage(user_settings, 90, strings.ROUND_CARD_AFFECTED_ACTIVITIES)
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', emojis.CARD_ROUND)
                        .replace('{boost_item}', 'round card')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, 'round-card', time_left,
                                                         message.channel.id, reminder_message)
                )
                await functions.add_reminder_reaction(message, reminder, user_settings)
                if user_settings.dnd_mode_enabled:
                    user_global_name = user.global_name if user.global_name is not None else user.name
                    user_name = f'**{user_global_name}**,'
                else:
                    user_name = user.mention
                if user_settings.auto_ready_enabled:
                    await message.channel.send(
                        f'{user_name} Auto-ready will be disabled while the round card is active.'
                    )

                
            # Mega boost
            search_strings = [
                '** uses a <:megaboost', #English
                '** uses a <:megaboost', #TODO: Spanish
                '** uses a <:megaboost', #TODO: Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_name_match = re.search(regex.NAME_FROM_MESSAGE_START, message_content)
                    if user_name_match:
                        user_name = user_name_match.group(1)
                    else:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a user for mega boost message.',
                                               message)
                        return
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_USE_MEGA_BOOST,
                                                    user_name=user_name)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for the mega boost message.',
                                               message)
                        return
                    if user is None: user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_boosts.enabled: return
                time_left = timedelta(days=30)
                if user_settings.user_pocket_watch_multiplier < 1: time_left *= 2
                reminder_message = (
                        user_settings.alert_boosts.message
                        .replace('{boost_emoji}', emojis.MEGA_BOOST)
                        .replace('{boost_item}', 'mega boost')
                    )
                user_name = user.global_name if user.global_name is not None else user.name
                reminder: reminders.Reminder = (
                    await reminders.insert_user_reminder(user.id, user_name, 'mega-boost', time_left,
                                                         message.channel.id, reminder_message)
                )
                if not user_settings.auto_healing_active:
                    await user_settings.update(auto_healing_active=True)
                await functions.add_reminder_reaction(message, reminder, user_settings)


# Initialization
def setup(bot: bridge.AutoShardedBot):
    bot.add_cog(BoostsCog(bot))
