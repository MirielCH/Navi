# pets.py

from datetime import timedelta
from math import ceil
import re

import discord
from discord import utils
from discord.ext import bridge, commands

from cache import messages
from cache import users as users_cache
from database import errors, reminders, users
from resources import emojis, exceptions, functions, logs, regex, settings, strings


class PetsCog(commands.Cog):
    """Cog that contains the pets detection commands"""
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

        if not message.embeds:
            message_content = message.content
            # Single pet adventure
            search_strings = [
                'your pet has started an adventure and will be back', #English 1 pet
                'pets have started an adventure!', #English multiple pets
                'tu mascota empezó una aventura y volverá', #Spanish 1 pet
                'tus mascotas han comenzado una aventura!', #Spanish multiple pets
                'seu pet começou uma aventura e voltará', #Portuguese 1 pet
                'seus pets começaram uma aventura!', #Portuguese multiple pets
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_PETS_ADVENTURE_START)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a command for pet adventure message.', message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_pets.enabled: return
                user_global_name = user.global_name if user.global_name is not None else user.name
                if not user_settings.pet_tip_read:
                    command_pets_list = await functions.get_slash_command(user_settings, 'pets list')
                    pet_message = (
                        f'**{user_global_name}**, please use {command_pets_list} to create pet reminders.'
                    )
                    pet_message = (
                        f'{pet_message}\n\n'
                        f'Tip: This is done fastest by sorting pets by their status:\n'
                        f"➜ {command_pets_list} `sort: status` "
                        f'(click through all pages with active pets)\n'
                    ) # Message split up like this because I'm unsure if I want to always send the first part
                    await user_settings.update(pet_tip_read=True)
                    await message.reply(pet_message)
                search_strings = [
                    'the following pets are back instantly', #English
                    'las siguientes mascotas están de vuelta instantaneamente', #Spanish
                    'os seguintes pets voltaram instantaneamente', #Portuguese
                ]
                if any(search_string in message_content.lower() for search_string in search_strings):
                    if user_settings.reactions_enabled: await message.add_reaction(emojis.SKILL_TIME_TRAVELER)
                    await message.reply(f"➜ {strings.SLASH_COMMANDS['pets claim']}")
                if 'voidog' in message.content.lower():
                    await message.reply(f"➜ {strings.SLASH_COMMANDS['pets claim']}")
                    if user_settings.reactions_enabled:
                        await message.add_reaction(emojis.SKILL_TIME_TRAVELER)
                        await message.add_reaction(emojis.PET_VOIDOG)

            search_strings = [
                'pet adventure(s) cancelled', #English
                'mascota(s) cancelada(s)', #Spanish
                'pets cancelada(s)', #Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is not None:
                    try:
                        user_settings: users.User = await users.get_user(user.id)
                    except exceptions.FirstTimeUserError:
                        return
                    user_global_name = user.global_name if user.global_name is not None else user.name
                    command_pets_list = await functions.get_slash_command(user_settings, 'pets list')
                    await message.reply(
                        f"**{user_global_name}**, please use {command_pets_list}"
                        f' to update your pet reminders.'
                    )
                    return
                user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_PETS_ADVENTURE_CANCEL)
                    )
                if user_command_message is None:
                    await functions.add_warning_reaction(message)
                    await errors.log_error('Couldn\'t find a command for pet cancel message.', message)
                    return
                user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_pets.enabled: return
                arguments = user_command_message.content.split()
                pet_ids = []
                for arg in arguments:
                    if arg not in ('rpg','pets','pet','adventure','adv','cancel'): pet_ids.append(arg.upper())
                if not pet_ids:
                    await functions.add_warning_reaction(message)
                    await errors.log_error('Couldn\'t find a pet ID for pet cancel message.', message)
                    return
                for pet_id in pet_ids:
                    activity = f'pets-{pet_id}'
                    try:
                        reminder: reminders.Reminder = await reminders.get_user_reminder(user.id, activity)
                    except exceptions.NoDataFoundError:
                        continue
                    await reminder.delete()
                    if reminder.record_exists:
                        logs.logger.error(
                            f'{utils.utcnow()}: Had an error deleting the pet reminder with activity '
                            f'{activity}.'
                        )
                if user_settings.reactions_enabled: await message.add_reaction(emojis.NAVI)

            # Pets claim when no pets are on adventures
            search_strings = [
                'there are no pet adventure rewards to claim', #English
                'no hay recompensas de pet adventure para reclamar', #Spanish
                'não há recompensas de pet adventure para coletar', #Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                user_command_message = None
                if user is None:
                    if message.mentions:
                        user = message.mentions[0]
                    else:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a user for pet claim without active pets message.', message)
                        return
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_pets.enabled: return
                if user_settings.ready_pets_claim_active:
                    await user_settings.update(ready_pets_claim_active=False)

            search_strings = [
                'it came back instantly!!', #English
                'volvio al instante!!', #Spanish
                'voltou instantaneamente!!', #Portuguese
            ]
            if any(search_string in message_content.lower() for search_string in search_strings):
                user = await functions.get_interaction_user(message)
                if user is None:
                    user_command_message = (
                        await messages.find_message(message.channel.id, regex.COMMAND_PETS_ADVENTURE_START)
                    )
                    if user_command_message is None:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Couldn\'t find a user for the pet time travel reaction.', message)
                        return
                    user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_pets.enabled: return
                if user_settings.reactions_enabled: await message.add_reaction(emojis.SKILL_TIME_TRAVELER)
                await message.reply(f"➜ {strings.SLASH_COMMANDS['pets claim']}")

        if message.embeds:
            embed: discord.Embed = message.embeds[0]
            message_author = message_description = icon_url = message_title = ''
            if embed.author is not None:
                message_author = str(embed.author.name)
                icon_url = embed.author.icon_url
            if embed.description is not None: message_description = str(embed.description)
            if embed.title is not None: message_title = embed.title
            if len(embed.fields) > 1:
                message_field_1_name = embed.fields[1].name
                message_field_1_value = embed.fields[1].value

            # Pet list
            search_strings = [
                'pets can collect items and coins, more information', #English
                'las mascotas puedes recoger items y coins, más información', #Spanish
                'pets podem coletar itens e coins, mais informações', #Portuguese
            ]
            if any(search_string in message_description.lower() for search_string in search_strings):
                pet_names_emojis = {
                    'cat': emojis.PET_CAT,
                    'voidog': emojis.PET_VOIDOG, # Needs to be before "dog"!
                    'dog': emojis.PET_DOG,
                    'dragon': emojis.PET_DRAGON,
                    'golden bunny': emojis.PET_GOLDEN_BUNNY,
                    'hamster': emojis.PET_HAMSTER,
                    'pumpkin bat': emojis.PET_PUMPKIN_BAT,
                    'pink fish': emojis.PET_PINK_FISH,
                    'snowball': emojis.PET_SNOWBALL,
                    'pony': emojis.PET_PONY,
                    'panda': emojis.PET_PANDA,
                    'penguin': emojis.PET_PENGUIN,
                    'snowman': emojis.PET_SNOWMAN,
                    'turtle': emojis.PET_TURTLE,
                    'worker': emojis.PET_WORKER,
                }
                user_id = user_name = user_command_message = None
                user = await functions.get_interaction_user(message)
                if user is None:
                    user_id_match = re.search(regex.USER_ID_FROM_ICON_URL, icon_url)
                    if user_id_match:
                        user_id = int(user_id_match.group(1))
                        user = await users_cache.get_or_fetch_user_by_id(self.bot, user_id)
                    if user is None:
                        user_name_match = re.search(regex.USERNAME_FROM_EMBED_AUTHOR, message_author)
                        if user_name_match:
                            user_name = user_name_match.group(1)
                            user_command_message = (
                                await messages.find_message(message.channel.id, regex.COMMAND_PETS,
                                                        user_name=user_name)
                            )
                        if not user_name_match or user_command_message is None:
                            await functions.add_warning_reaction(message)
                            await errors.log_error('User not found in pet list message.', message)
                            return
                        user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_pets.enabled: return
                reminder_created = False
                try:
                    summary_reminder_min = await reminders.get_user_reminder(user_id=user.id, activity='pets-MIN')
                except exceptions.NoDataFoundError:
                    summary_reminder_min = None
                try:
                    summary_reminder_max = await reminders.get_user_reminder(user_id=user.id, activity='pets-MAX')
                except exceptions.NoDataFoundError:
                    summary_reminder_max = None
                for field in embed.fields:
                    pet_id_match = re.search(r'`ID: (.+?)`', field.name)
                    pet_emoji = ''
                    for pet, emoji in pet_names_emojis.items():
                        if pet in field.name.lower():
                            pet_emoji = emoji
                            break
                    pet_action_timestring_match = re.search(r'status__:\*\* (.+?) \| \*\*(.+?)\*\*', field.value.lower())
                    if not pet_id_match: continue
                    pet_id = pet_id_match.group(1)
                    if not pet_action_timestring_match:
                        try:
                            reminder: reminders.Reminder = await reminders.get_user_reminder(user.id, f'pets-{pet_id}')
                            await reminder.delete()
                        except exceptions.NoDataFoundError:
                            pass
                        continue
                    pet_action = pet_action_timestring_match.group(1)
                    pet_actions = [
                        'finding', #English
                        'learning',
                        'drilling',
                        'buscando', #Spanish
                        'aprendiendo',
                        'perforando',
                        'procurando', #Portuguese
                        'aprendendo',
                        'perfuração',
                    ]
                    if pet_action not in pet_actions: continue
                    pet_timestring = pet_action_timestring_match.group(2)
                    current_time = utils.utcnow()
                    time_left = await functions.parse_timestring_to_timedelta(pet_timestring.lower())
                    bot_answer_time = message.edited_at if message.edited_at else message.created_at
                    time_elapsed = current_time - bot_answer_time
                    time_left -= time_elapsed
                    end_time = current_time + time_left
                    if time_left < timedelta(0): return # This can happen because the timeout edits pets list one last time
                    if summary_reminder_min is not None:
                        if end_time - timedelta(seconds=2) <= summary_reminder_min.end_time <= end_time + timedelta(seconds=2):
                            await summary_reminder_min.delete()
                            summary_reminder_min = None
                    if summary_reminder_max is not None:
                        if end_time - timedelta(seconds=2) <= summary_reminder_max.end_time <= end_time + timedelta(seconds=2):
                            await summary_reminder_max.delete()
                            summary_reminder_max = None
                    reminder_created = True
                    reminder_message = user_settings.alert_pets.message.replace('{id}', pet_id).replace('{emoji}',pet_emoji)
                    user_name = user.global_name if user.global_name is not None else user.name
                    reminder: reminders.Reminder = (
                        await reminders.insert_user_reminder(user.id, user_name, f'pets-{pet_id}', time_left,
                                                             message.channel.id, reminder_message)
                    )
                if reminder_created and user_settings.reactions_enabled: await message.add_reaction(emojis.NAVI)
                search_patterns = [
                    r'adventure__\*\*: (\d+?)/\d+\n', #English
                    r'aventura__\*\*: (\d+?)/\d+\n', #Spanish & Portuguese
                ]
                pet_adv_amount_match = await functions.get_match_from_patterns(search_patterns, message_description)
                if not pet_adv_amount_match:
                    await functions.add_warning_reaction(message)
                    await errors.log_error('Amount of pets in adventure in pet list message not found.', message)
                    return
                if pet_adv_amount_match.group(1) == '0' and user_settings.ready_pets_claim_active:
                    await user_settings.update(ready_pets_claim_active=False)


            # Pets claim
            search_strings = [
                'pet adventure rewards', #English 1
                'reward summary', #English 2
                'recompensas de pet adventure', #Spanish, Portuguese 1
                'resumen de recompensas', #Spanish 2
                'resumo de recompensas', #Portuguese 2
            ]
            if any(search_string in message_title.lower() for search_string in search_strings):
                user_id = user_name = user_command_message = None
                user = await functions.get_interaction_user(message)
                if user is None:
                    user_id_match = re.search(regex.USER_ID_FROM_ICON_URL, icon_url)
                    if user_id_match:
                        user_id = int(user_id_match.group(1))
                        user = await users_cache.get_or_fetch_user_by_id(self.bot, user_id)
                    if user is None:
                        user_name_match = re.search(regex.USERNAME_FROM_EMBED_AUTHOR, message_author)
                        if user_name_match:
                            user_name = user_name_match.group(1)
                            user_command_message = (
                                await messages.find_message(message.channel.id, regex.COMMAND_PETS_CLAIM)
                            )
                        if not user_name_match or user_command_message is None:
                            await functions.add_warning_reaction(message)
                            await errors.log_error('User not found in pet claim message.', message)
                            return
                        user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_pets.enabled: return
                if user_settings.ready_pets_claim_active:
                    await user_settings.update(ready_pets_claim_active=False)

            # Pets summary
            search_strings = [
                'this is a summary of your pets', #English
                'este es un sumario de tus mascotas', #Spanish
                'este é um resumo dos seus pets', #Portuguese
            ]
            if any(search_string in message_description.lower() for search_string in search_strings):
                user_id = user_name = user_command_message = None
                user = await functions.get_interaction_user(message)
                if user is None:
                    user_id_match = re.search(regex.USER_ID_FROM_ICON_URL, icon_url)
                    if user_id_match:
                        user_id = int(user_id_match.group(1))
                        user = await users_cache.get_or_fetch_user_by_id(self.bot, user_id)
                    if user is None:
                        user_name_match = re.search(regex.USERNAME_FROM_EMBED_AUTHOR, message_author)
                        if user_name_match:
                            user_name = user_name_match.group(1)
                            user_command_message = (
                                await messages.find_message(message.channel.id, regex.COMMAND_PETS_SUMMARY)
                            )
                        if not user_name_match or user_command_message is None:
                            await functions.add_warning_reaction(message)
                            await errors.log_error('User not found in pet summary message.', message)
                            return
                        user = user_command_message.author
                try:
                    user_settings: users.User = await users.get_user(user.id)
                except exceptions.FirstTimeUserError:
                    return
                if not user_settings.bot_enabled or not user_settings.alert_pets.enabled: return
                search_patterns_min = [
                    r'min time left\*\*: (.+?)\n', #English
                    r'tiempo mínimo restante\*\*: (.+?)\n', #Spanish
                    r'tempo restante\*\*: (.+?)\n', #Portuguese
                ]
                search_patterns_max = [
                    r'max time left\*\*: (.+?)$', #English
                    r'tiempo máximo restante\*\*: (.+?)$', #Spanish
                    r'tempo máximo restante\*\*: (.+?)$', #Portuguese
                ]
                timestring_min_match = await functions.get_match_from_patterns(search_patterns_min, message_field_1_value)
                timestring_max_match = await functions.get_match_from_patterns(search_patterns_max, message_field_1_value)
                if not timestring_min_match or not timestring_max_match:
                    await functions.add_warning_reaction(message)
                    await errors.log_error('Timestring for min or max pet not found in pet summary message.', message)
                    return
                timestrings = {
                    'min': timestring_min_match.group(1),
                    'max': timestring_max_match.group(1),
                }
                if timestrings['min'] != '--' or timestrings['max'] != '--':
                    current_time = utils.utcnow()
                    for timestring_type, timestring in timestrings.items():
                        if timestring_type == '--': continue
                        time_left = await functions.calculate_time_left_from_timestring(message, timestring)
                        end_time = current_time + time_left
                        if time_left < timedelta(0): return
                        reminder_exists = False
                        try:
                            pet_reminders = (
                                await reminders.get_active_user_reminders(user_id=user.id, activity='pets',
                                                                          end_time=end_time - timedelta(seconds=1))
                            )
                        except exceptions.NoDataFoundError:
                            pet_reminders = ()
                        for reminder in pet_reminders:
                            if reminder.activity == f'pets-{timestring_type}': continue
                            if end_time - timedelta(seconds=2) <= reminder.end_time <= end_time + timedelta(seconds=2):
                                reminder_exists = True
                        if not reminder_exists:
                            reminder_message = (
                                user_settings.alert_pets.message.replace('{id}', timestring_type.upper()).replace('{emoji}','').strip()
                            )
                            user_name = user.global_name if user.global_name is not None else user.name
                            reminder: reminders.Reminder = (
                                await reminders.insert_user_reminder(user.id, user_name, f'pets-{timestring_type.upper()}',
                                                                     time_left, message.channel.id, reminder_message)
                            )
                        if user_settings.reactions_enabled: await message.add_reaction(emojis.NAVI)
                if user_settings.ready_pets_claim_active and not user_settings.ready_pets_claim_after_every_pet:
                    search_patterns = [
                        r'claim\*\*: (\d+?)/(\d+?)\n', #English
                        r'reclamar\*\*: (\d+?)/(\d+?)\n', #Spanish
                        r'coletar\*\*: (\d+?)/(\d+?)\n', #Portuguese
                    ]
                    pet_claim_amount_match = await functions.get_match_from_patterns(search_patterns, message_field_1_value)
                    if not pet_claim_amount_match:
                        await functions.add_warning_reaction(message)
                        await errors.log_error('Amount of claimable pets in pet summary not found.', message)
                        return
                    pets_ready_to_claim = int(pet_claim_amount_match.group(1))
                    pets_total = int(pet_claim_amount_match.group(2))

                    if pets_ready_to_claim < pets_total:
                        await user_settings.update(ready_pets_claim_active=False)

# Initialization
def setup(bot: bridge.AutoShardedBot):
    bot.add_cog(PetsCog(bot))
