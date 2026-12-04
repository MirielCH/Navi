# reminders.py
"""Provides access to the tables "reminders_users" and "reminders_clans" in the database"""

from dataclasses import dataclass
from datetime import datetime, timedelta
import sqlite3
from typing import Any, Optional, Union

from discord import utils
from discord.ext import tasks

from database import cooldowns, errors
from resources import exceptions, functions, settings, strings


# Reminders scheduled for task creation / deletion
scheduled_for_tasks = {}
scheduled_for_deletion = {}


# Containers
@dataclass()
class Reminder():
    """Object that represents a record from the table "reminders_users" or "reminders_clans.
    The attribute "reminder_type" is set accordingly. If it is a user reminder, "clan_name" is None and vice versa."""
    activity: str
    channel_id: int
    clan_name: str | None
    custom_id: int | None
    end_time: datetime
    message: str
    reminder_type: str  # "clan" or "user"
    task_name: str # Unique Task name for scheduling tasks (<user_id>-<activity>)
    triggered: bool
    user_id: int | None
    user_name: str | None
    record_exists: bool = True

    async def delete(self) -> None:
        """Deletes the reminder record from the database. Also calls refresh().
        Also cancels and deletes an active task for this reminder.

        Raises
        ------
        RecordExistsError if there was no error but the record was not deleted.
        Also logs all errors to the database.
        """
        await _delete_reminder(self)
        await self.refresh()
        if self.record_exists:
            error_message = f'Reminder got deleted but record still exists.\n{self}'
            await errors.log_error(error_message)
            raise exceptions.RecordExistsError(error_message)

    async def refresh(self) -> None:
        """Refreshes clan data from the database.
        If the record doesn't exist anymore, "record_exists" will be set to False.
        All other values will stay on their old values before deletion (!).
        """
        try:
            if self.reminder_type == 'clan':
                new_settings = await get_clan_reminder(self.clan_name)
            else:
                new_settings = await get_user_reminder(self.user_id, self.activity, self.custom_id)
        except exceptions.NoDataFoundError as error:
            self.record_exists = False
            return
        self.activity = new_settings.activity
        self.channel_id = new_settings.channel_id
        self.clan_name = new_settings.clan_name
        self.custom_id = new_settings.custom_id
        self.end_time = new_settings.end_time
        self.message = new_settings.message
        self.reminder_type = new_settings.reminder_type
        self.task_name = new_settings.task_name
        self.triggered = new_settings.triggered
        self.user_id = new_settings.user_id
        self.user_name = new_settings.user_name

    async def update(self, **updated_settings) -> None:
        """Updates the clan record in the database. Also calls refresh().

        Arguments
        ---------
        updated_settings (column=value):
            activity: str
            channel_id: int
            clan_name: str
            custom_id: int
            end_time: datetime UTC
            message: str
            reminder_type: str  # "clan" or "user"
            triggered: bool
            user_id: int
            user_name: str
        """
        await _update_reminder(self, **updated_settings)
        await self.refresh()


# Tasks
@tasks.loop(seconds=10.0)
async def schedule_reminders():
    """Task that reads all due reminders from the database and schedules them for task creation"""
    try:
        due_user_reminders = await get_due_user_reminders()
    except exceptions.NoDataFoundError:
        due_user_reminders = ()
    try:
        due_clan_reminders = await get_due_clan_reminders()
    except exceptions.NoDataFoundError:
        due_clan_reminders = ()
    due_reminders = list(due_user_reminders) + list(due_clan_reminders)
    for reminder in due_reminders:
        try:
            scheduled_for_tasks[reminder.task_name] = reminder
            await reminder.update(triggered=True)
        except Exception as error:
            await errors.log_error(
                f'Error scheduling a reminder.\nFunction: schedule_reminders\nReminder: {reminder}\nError: {error}'
        )


# Miscellaneous functions
async def _dict_to_reminder(record: dict, user_id: int | None = None) -> Reminder:
    """Creates a Reminder object from a database record

    Arguments
    ---------
    record: Database record from table "reminders_users" or "reminders_clans" as a dict.

    Returns
    -------
    Reminder object.

    Raises
    ------
    LookupError if something goes wrong reading the dict. Also logs this error to the database.
    """
    function_name = '_dict_to_reminder'
    try:
        record_user_id = record.get('user_id_hash', None)
        custom_id = record.get('custom_id', None)
        user_name = None
        if not record_user_id:
            reminder_type = 'clan'
            task_name = f"{record['clan_name']}-{record['activity']}"
        else:
            reminder_type = 'user'
            sql = f'SELECT user_id_token FROM users WHERE user_id_hash=?'
            cur = settings.NAVI_DB.cursor()
            cur.execute(sql, (record['user_id_hash'],))
            if not user_id:
                user_id = int(functions.decrypt(dict(cur.fetchone())['user_id_token'])) # pyright: ignore
            user_name = functions.decrypt(record['user_name_token'])
            if custom_id is not None:
                task_name = f"{user_id}-{record['activity']}-{custom_id}"
            else:
                task_name = f"{user_id}-{record['activity']}"
        reminder = Reminder(
            activity = record['activity'],
            channel_id = int(functions.decrypt(record['channel_id_token'])), # pyright: ignore
            clan_name = record.get('clan_name', None),
            custom_id = record.get('custom_id', None),
            end_time = record['end_time'],
            message = record['message'],
            reminder_type = reminder_type,
            task_name = task_name,
            triggered = bool(record['triggered']),
            user_id = user_id,
            user_name = user_name,
            record_exists = True,
        )
    except Exception as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_DICT_TO_OBJECT.format(function=function_name, record=record)
        )
        raise LookupError(error)

    return reminder


# Read Data
async def get_user_reminder(user_id: int, activity: str, custom_id: Optional[int] = None) -> Reminder:
    """Gets all settings for a user reminder from a user id and an activity.

    Arguments
    ---------
    user_id: int
    activity: str
    custom_id: int - Only necessary if activity is "custom".

    Returns
    -------
    Reminder object

    Raises
    ------
    sqlite3.Error if something happened within the database.
    exceptions.NoDataFoundError if no reminder was found.
    LookupError if something goes wrong reading the dict.
    ValueError if activity is "custom" and custom_id is None.
    Also logs all errors to the database.
    """
    table = 'reminders_users'
    function_name = 'get_user_reminder'
    if activity == 'custom' and custom_id is None:
        raise ValueError('Activity "custom" given but custom_id is None.')
    sql = f'SELECT * FROM {table} WHERE user_id_hash=? AND activity=?'
    if custom_id is not None: sql = f'{sql} AND custom_id=?'
    try:
        cur = settings.NAVI_DB.cursor()
        cur.execute(sql, (functions.create_hash(user_id), activity)) if custom_id is None else cur.execute(sql, (functions.create_hash(user_id), activity, custom_id))
        record = cur.fetchone()
    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise
    if not record:
        raise exceptions.NoDataFoundError(
            f'No reminder data found in database for user "{user_id}" and activity "{activity}".'
        )
    reminder = await _dict_to_reminder(dict(record), user_id)

    return reminder


async def get_clan_reminder(clan_name: str) -> Reminder:
    """Gets all settings for a clan reminder from a clan name and an activity.

    Returns
    -------
    Reminder object

    Raises
    ------
    sqlite3.Error if something happened within the database.
    exceptions.NoDataFoundError if no guild was found.
    LookupError if something goes wrong reading the dict.
    Also logs all errors to the database.
    """
    table = 'reminders_clans'
    function_name = 'get_clan_reminder'
    sql = f'SELECT * FROM {table} WHERE clan_name=?'
    try:
        cur = settings.NAVI_DB.cursor()
        cur.execute(sql, (clan_name,))
        record = cur.fetchone()
    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise
    if not record:
        raise exceptions.NoDataFoundError(
            f'No reminder data found in database for clan "{clan_name}".'
        )
    reminder = await _dict_to_reminder(dict(record))

    return reminder


async def get_active_user_reminders(user_id: Optional[int] = None, activity: Optional[str] = None,
                                    end_time: Optional[datetime] = None) -> tuple[Reminder, ...]:
    """Gets all active reminders for all users or - if the argument user_id is set - for one user.

    Arguments
    ---------
    user_id: int - Limits reminders to this user if set.
    activity: str - Limits reminders to an activity that starts with this text.
    end_time: datetime - Sets the threshold. If set, only selects reminders > this time. If not set, uses current time.

    Returns
    -------
    Tuple[Reminder, ...]

    Raises
    ------
    sqlite3.Error if something happened within the database.
    exceptions.NoDataFoundError if no reminder was found.
    LookupError if something goes wrong reading the dict.
    Also logs all errors to the database.
    """
    table = 'reminders_users'
    function_name = 'get_active_user_reminders'
    sql = f'SELECT * FROM {table} WHERE end_time>?'
    if end_time is None:
        end_time = utils.utcnow()
    queries: list[Any] = [end_time,]
    if user_id is not None:
        sql = f'{sql} AND user_id_hash=?'
        queries.append(functions.create_hash(user_id))
    if activity is not None:
        sql = f"{sql} AND activity LIKE ?"
        queries.append(f'{activity}%')
    sql = f'{sql} ORDER BY end_time'
    try:
        cur = settings.NAVI_DB.cursor()
        cur.execute(sql, queries)
        records = cur.fetchall()
    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise

    if not records:
        error_message = 'No active user reminders found in database.'
        if user_id is not None: error_message = f'{error_message} User: {user_id}'
        raise exceptions.NoDataFoundError(error_message)
    reminders = []
    for record in records:
        reminder = await _dict_to_reminder(dict(record), user_id)
        reminders.append(reminder)

    return tuple(reminders)


async def get_active_clan_reminders(clan_name: Optional[str] = None) -> tuple[Reminder, ...]:
    """Gets all active reminders for all clans or - if the argument clan_name is set - for one clan.

    Returns
    -------
    Tuple[Reminder, ...]

    Raises
    ------
    sqlite3.Error if something happened within the database.
    exceptions.NoDataFoundError if no cooldown was found.
    LookupError if something goes wrong reading the dict.
    Also logs all errors to the database.
    """
    table = 'reminders_clans'
    function_name = 'get_active_clan_reminders'
    if clan_name is None:
        sql = f'SELECT * FROM {table} WHERE end_time>? ORDER BY end_time'
    else:
        sql = f'SELECT * FROM {table} WHERE clan_name=? AND end_time>? ORDER BY end_time'
    try:
        cur = settings.NAVI_DB.cursor()
        current_time = utils.utcnow()
        cur.execute(sql, (current_time,)) if clan_name is None else cur.execute(sql, (clan_name, current_time))
        records = cur.fetchall()
    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise

    if not records:
        error_message = 'No active clan reminders found in database.'
        if clan_name is not None: error_message = f'{error_message} Clan: {clan_name}'
        raise exceptions.NoDataFoundError(error_message)
    reminders = []
    for record in records:
        reminder = await _dict_to_reminder(dict(record))
        reminders.append(reminder)

    return tuple(reminders)


async def get_due_user_reminders(user_id: Optional[int] = None) -> tuple[Reminder, ...]:
    """Gets all reminders for all users or - if the argument user_id is set - for one user that are due within
    the next 15 seconds.

    Returns
    -------
    Tuple[Reminder, ...]
    Raises
    ------
    sqlite3.Error if something happened within the database.
    exceptions.NoDataFoundError if no cooldown was found.
    LookupError if something goes wrong reading the dict.
    Also logs all errors to the database.
    """
    table = 'reminders_users'
    function_name = 'get_due_user_reminders'
    if user_id is None:
        sql = f'SELECT * FROM {table} WHERE triggered=? AND end_time BETWEEN ? AND ?'
    else:
        sql = f'SELECT * FROM {table} WHERE user_id_hash=? AND triggered=? AND end_time BETWEEN ? AND ?'
    try:
        cur = settings.NAVI_DB.cursor()
        current_time = utils.utcnow()
        end_time = current_time + timedelta(seconds=15)
        triggered = False
        if user_id is None:
            cur.execute(sql, (triggered, current_time, end_time))
        else:
            cur.execute(sql, (functions.create_hash(user_id), triggered, current_time, end_time))
        records = cur.fetchall()
    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise

    if not records:
        error_message = 'No due user reminders found in database.'
        if user_id is not None: error_message = f'{error_message} User: {user_id}'
        raise exceptions.NoDataFoundError(error_message)
    reminders = []
    for record in records:
        reminder = await _dict_to_reminder(dict(record), user_id)
        reminders.append(reminder)

    return tuple(reminders)


async def get_due_clan_reminders(clan_name: Optional[str] = None) -> tuple[Reminder, ...]:
    """Gets all reminders for all clans or - if the argument clan_name is set - for one clan that are due within
    the next 15 seconds.

    Returns
    -------
    Tuple[Reminder, ...]

    Raises
    ------
    sqlite3.Error if something happened within the database.
    exceptions.NoDataFoundError if no cooldown was found.
    LookupError if something goes wrong reading the dict.
    Also logs all errors to the database.
    """
    table = 'reminders_clans'
    function_name = 'get_due_clan_reminders'
    if clan_name is None:
        sql = f'SELECT * FROM {table} WHERE triggered=? AND end_time BETWEEN ? AND ?'
    else:
        sql = f'SELECT * FROM {table} WHERE clan_name=? AND triggered=? AND end_time BETWEEN ? AND ?'
    try:
        cur = settings.NAVI_DB.cursor()
        current_time = utils.utcnow()
        end_time  = current_time + timedelta(seconds=15)
        triggered = False
        if clan_name is None:
            cur.execute(sql, (triggered, current_time, end_time))
        else:
            cur.execute(sql, (clan_name, triggered, current_time, end_time))
        records = cur.fetchall()
    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise

    if not records:
        error_message = 'No due clan reminders found in database.'
        if clan_name is not None: error_message = f'{error_message} Clan: {clan_name}'
        raise exceptions.NoDataFoundError(error_message)
    reminders = []
    for record in records:
        reminder = await _dict_to_reminder(dict(record))
        reminders.append(reminder)

    return tuple(reminders)


async def get_old_user_reminders(user_id: Optional[int] = None) -> tuple[Reminder, ...]:
    """Gets all reminders for all users or - if the argument user_id is set - for one user that are have an end time
    more than 20 seconds in the past.

    Returns
    -------
    Tuple[Reminder, ...]

    Raises
    ------
    sqlite3.Error if something happened within the database.
    exceptions.NoDataFoundError if no cooldown was found.
    LookupError if something goes wrong reading the dict.
    Also logs all errors to the database.
    """
    table = 'reminders_users'
    function_name = 'get_old_user_reminders'
    if user_id is None:
        sql = f'SELECT * FROM {table} WHERE end_time < ?'
    else:
        sql = f'SELECT * FROM {table} WHERE user_id_hash=? AND end_time < ?'
    try:
        cur = settings.NAVI_DB.cursor()
        end_time = utils.utcnow() - timedelta(seconds=20)
        cur.execute(sql, (end_time,)) if user_id is None else cur.execute(sql, (functions.create_hash(user_id), end_time))
        records = cur.fetchall()
    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise

    if not records:
        error_message = 'No old user reminders found in database.'
        if user_id is not None: error_message = f'{error_message} User: {user_id}'
        raise exceptions.NoDataFoundError(error_message)
    reminders = []
    for record in records:
        reminder = await _dict_to_reminder(dict(record), user_id)
        reminders.append(reminder)

    return tuple(reminders)


async def get_old_clan_reminders(clan_name: Optional[str] = None) -> tuple[Reminder, ...]:
    """Gets all reminders for all clans or - if the argument clan_name is set - for one clan that are have an end time
    more than 20 seconds in the past.

    Returns
    -------
    Tuple[Reminder, ...]

    Raises
    ------
    sqlite3.Error if something happened within the database.
    exceptions.NoDataFoundError if no cooldown was found.
    LookupError if something goes wrong reading the dict.
    Also logs all errors to the database.
    """
    table = 'reminders_clans'
    function_name = 'get_old_clan_reminders'
    if clan_name is None:
        sql = f'SELECT * FROM {table} WHERE end_time < ?'
    else:
        sql = f'SELECT * FROM {table} WHERE clan_name=? AND end_time < ?'
    try:
        cur = settings.NAVI_DB.cursor()
        end_time = utils.utcnow() - timedelta(seconds=20)
        cur.execute(sql, (end_time,)) if clan_name is None else cur.execute(sql, (clan_name, end_time))
        records = cur.fetchall()
    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise

    if not records:
        error_message = 'No old clan reminders found in database.'
        if clan_name is not None: error_message = f'{error_message} Clan: {clan_name}'
        raise exceptions.NoDataFoundError(error_message)
    reminders = []
    for record in records:
        reminder = await _dict_to_reminder(dict(record))
        reminders.append(reminder)

    return tuple(reminders)


# Write Data
async def _delete_reminder(reminder: Reminder) -> None:
    """Deletes reminder record. Use Reminder.delete() to trigger this function.
    Also cancels and deletes an active task for this reminder.

    Raises
    ------
    sqlite3.Error if something happened within the database.
    NoArgumentsError if no kwargs are passed (need to pass at least one)
    Also logs all errors to the database.
    """
    function_name = '_delete_reminder'
    if reminder.reminder_type == 'user':
        table = 'reminders_users'
        sql = f'DELETE FROM {table} WHERE user_id_hash=? AND activity=?'
    else:
        table = 'reminders_clans'
        sql = f'DELETE FROM {table} WHERE clan_name=? AND activity=?'
    if reminder.activity == 'custom': sql = f'{sql} AND custom_id=?'
    try:
        cur = settings.NAVI_DB.cursor()
        reminder_id = functions.create_hash(reminder.user_id) if reminder.reminder_type == 'user' else reminder.clan_name
        if reminder.activity == 'custom':
            cur.execute(sql, (reminder_id, reminder.activity, reminder.custom_id))
        else:
            cur.execute(sql, (reminder_id, reminder.activity))
    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise


async def _update_reminder(reminder: Reminder, **updated_settings) -> None:
    """Updates reminder record. Use Reminder.update() to trigger this function.

    Arguments
    ---------
    reminder: Reminder
    updated_settings (column=value):
        activity: str
        channel_id: int
        clan_name: str
        custom_id: int
        end_time: datetime UTC
        message: str
        reminder_type: str  # "clan" or "user"
        triggered: bool
        user_id: int
        user_name: str

    Raises
    ------
    sqlite3.Error if something happened within the database.
    NoArgumentsError if no updated_settings are passed (need to pass at least one)
    Also logs all errors to the database.
    """
    table = 'reminders_users' if reminder.reminder_type == 'user' else 'reminders_clans'
    function_name = '_update_reminder'
    if not updated_settings:
        await errors.log_error(
            strings.INTERNAL_ERROR_NO_ARGUMENTS.format(table=table, function=function_name)
        )
        raise exceptions.NoArgumentsError('You need to specify at least one keyword argument.')
    end_time = updated_settings['end_time'] if 'end_time' in updated_settings else reminder.end_time
    time_left = end_time - utils.utcnow()
    triggered = False if time_left.total_seconds() > 15 else True
    if 'triggered' not in updated_settings: updated_settings['triggered'] = triggered
    if 'user_id' in updated_settings:
        updated_settings['user_id_hash'] = functions.create_hash(updated_settings['user_id'])
        del updated_settings['user_id']
    if 'channel_id' in updated_settings:
        updated_settings['channel_id_token'] = functions.encrypt(updated_settings['channel_id'])
        del updated_settings['channel_id']
    if 'user_name' in updated_settings:
        updated_settings['user_name_token'] = functions.encrypt(updated_settings['user_name'])
        del updated_settings['user_name']
    try:
        cur = settings.NAVI_DB.cursor()
        sql = f'UPDATE {table} SET'
        for updated_setting in updated_settings:
            sql = f'{sql} {updated_setting} = :{updated_setting},'
        sql = sql.strip(",")
        updated_settings['activity_old'] = reminder.activity
        sql = f'{sql} WHERE activity = :activity_old'
        if reminder.reminder_type == 'user':
            updated_settings['user_id_hash_old'] = functions.create_hash(reminder.user_id)
            sql = f'{sql} AND user_id_hash = :user_id_hash_old'
        else:
            updated_settings['clan_name_old'] = reminder.clan_name
            sql = f'{sql} AND clan_name = :clan_name_old'
        if reminder.activity == 'custom':
            updated_settings['custom_id_old'] = reminder.custom_id
            sql = f'{sql} AND custom_id = :custom_id_old'
        cur.execute(sql, updated_settings)
    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise
    if triggered: scheduled_for_tasks[reminder.task_name] = reminder


async def insert_user_reminder(user_id: int, user_name: str, activity: str, time_left: timedelta,
                               channel_id: int, message: str, overwrite_message: Optional[bool] = True) -> Reminder:
    """Inserts a user reminder record.
    This function first checks if a reminder exists. If yes, the existing reminder will be updated instead and
    no new record is inserted.
    If end_time is less than 16 seconds in the future, this also creates a background task.

    Arguments
    ---------
    overwrite_message: bool - If a reminder exists, this controls if the message gets updated or not.

    Returns
    -------
    Reminder object with the newly created reminder.

    Raises
    ------
    sqlite3.Error if something happened within the database.
    Also logs all errors to the database.
    """
    function_name = 'insert_user_reminder'
    table = 'reminders_users'
    end_time = (utils.utcnow() + time_left)
    end_time = end_time.replace(microsecond=999_999)
    custom_id = None
    triggered = False if time_left.total_seconds() > 15 else True
    try:
        cur = settings.NAVI_DB.cursor()
        if activity == 'custom':
            sql = f'SELECT custom_id FROM {table} WHERE user_id_hash = ? AND activity = ? ORDER BY custom_id ASC'
            cur.execute(sql, (functions.create_hash(user_id), 'custom',))
            record_custom_reminders = cur.fetchall()
            if not record_custom_reminders:
                custom_id = 1
            else:
                highest_custom_id = record_custom_reminders[-1]['custom_id']
                if highest_custom_id is None:
                    custom_id = 1
                else:
                    if highest_custom_id > len(record_custom_reminders):
                        reminder_count = 1
                        for record in record_custom_reminders:
                            if reminder_count == record['custom_id']:
                                custom_id = reminder_count = reminder_count + 1
                            else:
                                custom_id = reminder_count
                                break
                    else:
                        custom_id = highest_custom_id + 1

    except sqlite3.Error as error:
        await errors.log_error(
            strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
        )
        raise
    reminder = None
    if activity != 'custom':
        try:
            reminder = await get_user_reminder(user_id, activity)
        except exceptions.NoDataFoundError:
            pass
    if reminder is not None:
        if overwrite_message:
            await reminder.update(end_time=end_time, user_name=user_name, channel_id=channel_id, message=message)
        else:
            await reminder.update(end_time=end_time, user_name=user_name, channel_id=channel_id)
    else:
        sql = (
            f'INSERT INTO {table} (user_id_hash, activity, end_time, channel_id_token, user_name_token, message, custom_id, triggered) '
            f'VALUES (?, ?, ?, ?, ?, ?, ?, ?)'
        )
        try:
            cur.execute(sql, (functions.create_hash(user_id), activity, end_time, functions.encrypt(channel_id),
                              functions.encrypt(user_name), message, custom_id, triggered))
        except sqlite3.Error as error:
            await errors.log_error(
                strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
            )
            raise
        reminder = await get_user_reminder(user_id, activity, custom_id)

    # Create background task if necessary
    if triggered:
        scheduled_for_tasks[reminder.task_name] = reminder
    else:
        scheduled_for_deletion[reminder.task_name] = reminder

    return reminder


async def insert_clan_reminder(clan_name: str, time_left: timedelta, channel_id: int, message: str) -> Reminder:
    """Inserts a clan reminder record.
    This function first checks if a reminder exists. If yes, the existing reminder will be updated instead and
    no new record is inserted.
    If end_time is less than 16 seconds in the future, this also creates a background task.

    Returns
    -------
    Reminder object with the newly created reminder.

    Raises
    ------
    sqlite3.Error if something happened within the database.
    Also logs all errors to the database.
    """
    function_name = 'insert_clan_reminder'
    table = 'reminders_clans'
    reminder = None
    try:
        reminder = await get_clan_reminder(clan_name)
    except exceptions.NoDataFoundError:
        pass
    end_time = utils.utcnow() + time_left
    triggered = False if time_left.total_seconds() > 15 else True
    if reminder is not None:
        await reminder.update(end_time=end_time, channel_id=channel_id, message=message, triggered=triggered)
    else:
        sql = (
            f'INSERT INTO {table} (clan_name, activity, end_time, channel_id_token, message, triggered) '
            f'VALUES (?, ?, ?, ?, ?, ?)'
        )
        try:
            cur = settings.NAVI_DB.cursor()
            cur.execute(sql, (clan_name, 'guild', end_time, functions.encrypt(channel_id), message, triggered))
        except sqlite3.Error as error:
            await errors.log_error(
                strings.INTERNAL_ERROR_SQLITE3.format(error=error, table=table, function=function_name, sql=sql)
            )
            raise
        reminder = await get_clan_reminder(clan_name)
    # Create background task if necessary
    if triggered:
        scheduled_for_tasks[reminder.task_name] = reminder
    else:
        scheduled_for_deletion[reminder.task_name] = reminder
    return reminder


async def reduce_reminder_time(user_settings, time_reduction: Union[timedelta, str], activities: list[str]) -> None:
    """Reduces the end time of all user reminders affected by sleepy potions of one user by a certain amount.
    If the new end time is within the next 15 seconds, the reminder is immediately scheduled.
    If the new end time is in the past, the reminder is deleted.

    Arguments
    ---------
    user_settings: User settings
    time_reduction: timedelta with the time to be removed or the string 'half'. The latter will recude all reminders
    for half of their remaining amount.
    activities: List with the affected activities

    Raises
    ------
    ValueError if time_reduction is neither time_delta nor the string 'half'
    """
    current_time = utils.utcnow()
    if 'hunt' in activities and user_settings.hunt_end_time > current_time:
        if isinstance(time_reduction, str):
            if time_reduction == 'half':
                remaining_time = user_settings.hunt_end_time - current_time
                reduced_time = remaining_time / 2
            else:
                raise ValueError('Argument "time_reduction" is neither a timedelta nor the string \'half\'.')
        else:
            reduced_time = time_reduction
        await user_settings.update(hunt_end_time=user_settings.hunt_end_time - reduced_time)
    try:
        reminders = await get_active_user_reminders(user_settings.user_id)
    except exceptions.NoDataFoundError:
        return
    for reminder in reminders:
        if reminder.activity not in activities: continue
        if isinstance(time_reduction, str):
            if time_reduction == 'half':
                remaining_time = reminder.end_time - current_time
                reduced_time = remaining_time / 2
            else:
                raise ValueError('Argument "time_reduction" is neither a timedelta nor the string \'half\'.')
        else:
            reduced_time = time_reduction
        reminder_message = reminder.message
        new_end_time = reminder.end_time - reduced_time
        time_left = new_end_time - current_time
        if reminder.activity == 'hunt':
            last_hunt_mode = user_settings.last_hunt_mode.replace('together', '').strip()
            if not user_settings.hunt_reminders_combined:
                try:
                    hunt_partner_reminder = await get_user_reminder(user_settings.user_id, 'hunt-partner')
                    if time_left.total_seconds() <= 0 and hunt_partner_reminder.end_time <= current_time:
                        last_hunt_mode = f'{last_hunt_mode} together'
                    elif hunt_partner_reminder.end_time <= new_end_time:
                        last_hunt_mode = f'{last_hunt_mode} together'
                except exceptions.NoDataFoundError:
                    last_hunt_mode = f'{last_hunt_mode} together'
                reminder_message = user_settings.alert_hunt.message.replace('{command}', last_hunt_mode)
            await user_settings.update(last_hunt_mode=last_hunt_mode)
        if time_left.total_seconds() <= 0:
            scheduled_for_deletion[reminder.task_name] = reminder
            await reminder.delete()
        elif 1 <= time_left.total_seconds() <= 15:
            await reminder.update(end_time=new_end_time, triggered=True, message=reminder_message)
            scheduled_for_tasks[reminder.task_name] = reminder
        else:
            await reminder.update(end_time=new_end_time, message=reminder_message)


async def reduce_reminder_time_percentage(user_settings, percentage: float, activities: list[str]) -> None:
    """Reduces the end time of user reminders by a certain percentage of the cooldown.
    If the new end time is within the next 15 seconds, the reminder is immediately scheduled.
    If the new end time is in the past, the reminder is deleted.
    Note that the percentage is calculated based on the full cooldown.

    Arguments
    ---------
    user_settings: user settings
    percentage: Percentage to reduce (1-100)
    activities: List with the affected activities
    """
    current_time = utils.utcnow()
    if 'hunt' in activities and user_settings.hunt_end_time > current_time:
        cooldown = await cooldowns.get_cooldown('hunt')
        user_donor_tier = 3 if user_settings.user_donor_tier > 3 else user_settings.user_donor_tier
        if cooldown.donor_affected:
            cooldown_seconds = (cooldown.actual_cooldown_mention()
                                * settings.DONOR_COOLDOWNS[user_donor_tier])
        else:
            cooldown_seconds = cooldown.actual_cooldown_mention()
        time_left = user_settings.hunt_end_time - current_time
        time_left_new_seconds = time_left.total_seconds() - (cooldown_seconds * ((percentage) / 100))
        time_left_new = timedelta(seconds=time_left_new_seconds)
        new_end_time = current_time + time_left_new
        await user_settings.update(hunt_end_time=user_settings.hunt_end_time + time_left_new)
    try:
        reminders = await get_active_user_reminders(user_settings.user_id)
    except exceptions.NoDataFoundError:
        return
    for reminder in reminders:
        if reminder.activity not in activities: continue
        cooldown = await cooldowns.get_cooldown(reminder.activity)
        user_donor_tier = 3 if user_settings.user_donor_tier > 3 else user_settings.user_donor_tier
        if cooldown.donor_affected:
            cooldown_seconds = (cooldown.actual_cooldown_mention()
                                * settings.DONOR_COOLDOWNS[user_donor_tier])
        else:
            cooldown_seconds = cooldown.actual_cooldown_mention()
        time_left = reminder.end_time - current_time
        time_left_new_seconds = time_left.total_seconds() - (cooldown_seconds * ((percentage) / 100))
        time_left_new = timedelta(seconds=time_left_new_seconds)
        new_end_time = current_time + time_left_new
        if time_left_new_seconds <= 0:
            reminder.end_time = current_time + timedelta(seconds=1)
            scheduled_for_tasks[reminder.task_name] = reminder
            scheduled_for_deletion[reminder.task_name] = reminder
            await reminder.delete()
        elif 1 <= time_left.total_seconds() <= 15:
            await reminder.update(end_time=new_end_time, triggered=True)
            scheduled_for_tasks[reminder.task_name] = reminder
        else:
            await reminder.update(end_time=new_end_time)


async def increase_reminder_time_percentage(user_settings, percentage: float, activities: list[str]) -> None:
    """Increases the end time of user reminders by a certain percentage of the cooldown.
    Doesn't affect reminders already scheduled.
    Note that the percentage is calculated based on the full cooldown.

    Arguments
    ---------
    user_settings: The user settings
    percentage: Percentage to increase (1-100)
    for half of their remaining amount.
    activities: List with the affected activities
    
    Raises
    ------
    ValueError if time_reduction is neither time_delta nor the string 'half'
    """
    current_time = utils.utcnow()
    if 'hunt' in activities and user_settings.hunt_end_time > current_time:
        cooldown = await cooldowns.get_cooldown('hunt')
        user_donor_tier = 3 if user_settings.user_donor_tier > 3 else user_settings.user_donor_tier
        if cooldown.donor_affected:
            cooldown_seconds = (cooldown.actual_cooldown_mention()
                                * settings.DONOR_COOLDOWNS[user_donor_tier])
        else:
            cooldown_seconds = cooldown.actual_cooldown_mention()
        time_left = user_settings.hunt_end_time - current_time
        time_left_new_seconds = time_left.total_seconds() + (cooldown_seconds * ((percentage) / 100))
        time_left_new = timedelta(seconds=time_left_new_seconds)
        new_end_time = current_time + time_left_new
        await user_settings.update(hunt_end_time=user_settings.hunt_end_time + time_left_new)
    try:
        reminders = await get_active_user_reminders(user_settings.user_id)
    except exceptions.NoDataFoundError:
        return
    for reminder in reminders:
        if reminder.activity not in activities: continue
        cooldown = await cooldowns.get_cooldown(reminder.activity)
        user_donor_tier = 3 if user_settings.user_donor_tier > 3 else user_settings.user_donor_tier
        if cooldown.donor_affected:
            cooldown_seconds = (cooldown.actual_cooldown_mention()
                                * settings.DONOR_COOLDOWNS[user_donor_tier])
        else:
            cooldown_seconds = cooldown.actual_cooldown_mention()
        time_left = reminder.end_time - current_time
        time_left_new_seconds = time_left.total_seconds() + (cooldown_seconds * ((percentage) / 100))
        time_left_new = timedelta(seconds=time_left_new_seconds)
        new_end_time = current_time + time_left_new
        if reminder.triggered:
            scheduled_for_deletion[reminder.task_name] = reminder
        await reminder.update(end_time=new_end_time, triggered=False)