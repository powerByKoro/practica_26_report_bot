from telebot import types
import telebot
from fuzzywuzzy import fuzz
import openpyxl
import config
import os
import logging
import json
from datetime import datetime, timedelta
import threading
from utils import extract_field, escape_markdown
import schedule
import time
import html
from collections import defaultdict
import asyncio
import csv
import io
from typing import Optional

# ==================== НАСТРОЙКА ЛОГГЕРА ====================
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ==================== ПЕРЕМЕННЫЕ ДЛЯ УПРАВЛЕНИЯ ОТЧЕТАМИ ====================
current_report_message_id = None  # Текущий отчет (обновляется)
frozen_report_message_id = None  # Замороженный отчет (не обновляется)
report_frozen = False  # Флаг заморозки отчета


# ==================== ТОКЕН И ПАРАМЕТРЫ ИЗ КОНФИГА ====================
TOKEN = config.BOT_TOKEN
NOTIFICATION_CHAT_ID = config.NOTIFICATION_CHAT_ID
EXCEL_FILE_PATH = os.path.join(os.path.dirname(__file__), config.EXCEL_FILE_PATH)

# ==================== ЭКЗЕМПЛЯР БОТА ====================
bot = telebot.TeleBot(TOKEN)

# ==================== МЕНЕДЖЕР СЕССИЙ TELEHON ====================
class TelethonSessionManager:
    """Глобальный менеджер для управления сессией Telethon"""
    
    _instance: Optional['TelethonSessionManager'] = None
    _lock = threading.Lock()
    
    def __new__(cls):
        """Реализация Singleton паттерна"""
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance
    
    def __init__(self):
        """Инициализация менеджера (выполняется один раз)"""
        if not hasattr(self, '_initialized') or not self._initialized:
            self.client = None
            self.client_lock = threading.Lock()
            self.is_connected = False
            self.loop = None  # Будем хранить event loop
            self._logger = logging.getLogger(__name__ + '.TelethonManager')
            self._initialized = True
            self._logger.info("TelethonSessionManager инициализирован")
    
    def _ensure_loop(self):
        """Создает event loop в отдельном потоке если его нет"""
        if self.loop is None:
            self.loop = asyncio.new_event_loop()
            
            # Запускаем loop в отдельном потоке
            def run_loop():
                asyncio.set_event_loop(self.loop)
                self.loop.run_forever()
            
            thread = threading.Thread(target=run_loop, daemon=True)
            thread.start()
            self._logger.info("Event loop запущен в отдельном потоке")
    
    async def _connect_internal(self) -> bool:
        """Внутренняя функция подключения (выполняется в event loop)"""
        from telethon import TelegramClient
        from config import API_ID, API_HASH, PHONE_NUMBER
        
        with self.client_lock:
            if self.is_connected and self.client:
                self._logger.info("Telethon сессия уже подключена")
                return True
            
            try:
                self._logger.info(f"Подключаю Telethon сессию для {PHONE_NUMBER}...")
                
                # Создаем клиента с уникальным именем сессии для бота
                self.client = TelegramClient(
                    f"session_bot_{PHONE_NUMBER}",
                    API_ID,
                    API_HASH,
                    system_version='4.16.30-vxCUSTOM',
                    loop=self.loop  # Используем наш event loop
                )
                
                # Подключаемся
                await self.client.start(PHONE_NUMBER)
                self.is_connected = True
                
                self._logger.info("✅ Telethon сессия успешно подключена")
                return True
                
            except Exception as e:
                self._logger.error(f"❌ Ошибка подключения Telethon: {e}")
                self.is_connected = False
                return False
    
    def connect(self) -> bool:
        """Устанавливает соединение с Telegram (синхронный интерфейс)"""
        self._ensure_loop()
        
        # Запускаем в event loop
        future = asyncio.run_coroutine_threadsafe(
            self._connect_internal(), 
            self.loop
        )
        return future.result(timeout=30)  # 30 секунд таймаут
    
    def get_client(self):
        """Возвращает клиент Telethon, при необходимости подключаясь"""
        if not self.is_connected or not self.client:
            success = self.connect()
            if not success:
                raise ConnectionError("Не удалось подключиться к Telegram через Telethon")
        
        return self.client
    
    def run_in_loop(self, coro):
        """Запускает корутину в нашем event loop"""
        self._ensure_loop()
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return future.result(timeout=300)  # 5 минут для операций с участниками
    
    def get_chats(self):
        """Получает список доступных чатов (синхронный интерфейс)"""
        async def _get_chats():
            try:
                client = self.get_client()
                
                from telethon.tl.functions.messages import GetDialogsRequest
                from telethon.tl.types import InputPeerEmpty
                
                # Получаем диалоги
                result = await client(GetDialogsRequest(
                    offset_date=None,
                    offset_id=0,
                    offset_peer=InputPeerEmpty(),
                    limit=200,
                    hash=0
                ))
                
                # Фильтруем группы
                groups = []
                for chat in result.chats:
                    try:
                        if hasattr(chat, 'megagroup') and chat.megagroup:
                            groups.append(chat)
                    except:
                        continue
                
                return groups
                
            except Exception as e:
                self._logger.error(f"Ошибка получения списка чатов: {e}")
                raise
        
        return self.run_in_loop(_get_chats())
    
    def export_chat_members(self, target_chat):
        """Экспортирует участников указанного чата (синхронный интерфейс)"""
        async def _export_chat_members():
            try:
                client = self.get_client()
                
                from telethon.tl.functions.channels import GetFullChannelRequest
                
                # Получаем участников
                all_participants = await client.get_participants(target_chat)
                total = len(all_participants)
                
                if total == 0:
                    raise ValueError(f"В чате не найдено участников")
                
                # Получаем полную информацию о чате
                try:
                    full_channel = await client(GetFullChannelRequest(target_chat.id))
                    participants_count = full_channel.full_chat.participants_count
                except:
                    participants_count = total
                
                return all_participants, total, participants_count
                
            except Exception as e:
                self._logger.error(f"Ошибка экспорта участников: {e}")
                raise
        
        return self.run_in_loop(_export_chat_members())


# Создаем глобальный экземпляр менеджера
telethon_manager = TelethonSessionManager()


# Глобальные переменные для экспорта
chat_list_cache = []  # Будет хранить полные объекты чатов
chat_list_cache_time = None

# Создаем менеджер для асинхронного запуска Telethon
class TelethonManager:
    """Менеджер для работы с Telethon в отдельном потоке"""
    
    def __init__(self):
        self.loop = None
        self.client = None
        self.running = False
        
    def start_loop(self):
        """Запускает event loop в отдельном потоке"""
        if not self.running:
            self.loop = asyncio.new_event_loop()
            threading.Thread(target=self._run_loop, daemon=True).start()
            self.running = True
            
    def _run_loop(self):
        """Запускает event loop"""
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()
        
    async def _create_client(self):
        """Создает клиента Telethon"""
        from telethon import TelegramClient
        from config import API_ID, API_HASH, PHONE_NUMBER
        
        self.client = TelegramClient(
            f'session_export',
            API_ID,
            API_HASH,
            system_version='4.16.30-vxCUSTOM'
        )
        await self.client.start(PHONE_NUMBER)
        return self.client
        
    def run_coroutine(self, coro):
        """Запускает корутину в event loop"""
        if not self.running:
            self.start_loop()
            
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return future.result()

def delete_messages(chat_id, message_ids):
    """Удаляет несколько сообщений по их ID."""
    for msg_id in message_ids:
        try:
            bot.delete_message(chat_id, msg_id)
            logger.debug(f"✅ Удалено сообщение ID: {msg_id}")
        except Exception as e:
            # Игнорируем ошибки, если сообщение уже удалено или нет прав
            if "message to delete not found" not in str(e) and "message can't be deleted" not in str(e):
                logger.debug(f"⚠️ Не удалось удалить сообщение {msg_id}: {e}")

def cleanup_conversation(chat_id, messages_to_keep=None):
    """
    Удаляет промежуточные сообщения диалога.
    messages_to_keep: список ID сообщений, которые нужно сохранить
    """
    # Здесь можно добавить логику для отслеживания и удаления сообщений
    # Пока что это заглушка, реализуем ниже
    pass
                
class DialogManager:
    """Управляет диалогами и очисткой сообщений."""
    
    def __init__(self):
        self.user_dialogs = defaultdict(list)  # user_id -> [message_ids]
        self.lock = threading.Lock()
    
    def add_message(self, user_id, message_id):
        """Добавляет сообщение в историю диалога."""
        with self.lock:
            self.user_dialogs[user_id].append({
                'id': message_id,
                'timestamp': datetime.now()
            })
            # Ограничиваем историю последними 20 сообщениями
            if len(self.user_dialogs[user_id]) > 20:
                self.user_dialogs[user_id] = self.user_dialogs[user_id][-20:]
    
    def cleanup_dialog(self, user_id, keep_last_n=2):
        """Очищает старые сообщения диалога, оставляя последние N."""
        with self.lock:
            if user_id not in self.user_dialogs:
                return []
            
            messages = self.user_dialogs[user_id]
            if len(messages) <= keep_last_n:
                return []
            
            # Определяем, какие сообщения удалить
            to_delete = messages[:-keep_last_n]
            to_keep = messages[-keep_last_n:]
            
            # Оставляем только последние N
            self.user_dialogs[user_id] = to_keep
            
            # Возвращаем ID для удаления
            return [msg['id'] for msg in to_delete]
    
    def keep_only_last(self, user_id, message_id):
        """Оставляет только указанное сообщение, остальные помечает на удаление."""
        with self.lock:
            if user_id not in self.user_dialogs:
                return []
            
            messages = self.user_dialogs[user_id]
            to_delete = []
            
            # Находим все сообщения, кроме указанного
            for msg in messages:
                if msg['id'] != message_id:
                    to_delete.append(msg['id'])
            
            # Оставляем только указанное сообщение
            self.user_dialogs[user_id] = [msg for msg in messages if msg['id'] == message_id]
            
            return to_delete
    
    def clear_dialog(self, user_id):
        """Полностью очищает диалог пользователя."""
        with self.lock:
            if user_id in self.user_dialogs:
                messages = self.user_dialogs[user_id]
                del self.user_dialogs[user_id]
                return [msg['id'] for msg in messages]
            return []
    
    def get_user_messages(self, user_id):
        """Возвращает все сообщения пользователя."""
        with self.lock:
            return self.user_dialogs.get(user_id, [])

# Создаем глобальный экземпляр менеджера диалогов
dialog_manager = DialogManager()

def save_report_message_ids():
    """Сохраняет идентификаторы сообщений отчетов в файл."""
    data = {
        "current": {
            "chat_id": NOTIFICATION_CHAT_ID,
            "message_id": current_report_message_id,
            "last_update": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        } if current_report_message_id else None,
        "frozen": {
            "chat_id": NOTIFICATION_CHAT_ID,
            "message_id": frozen_report_message_id,
            "freeze_time": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        } if frozen_report_message_id else None,
        "report_frozen": report_frozen
    }
    with open("report_message_id.json", "w") as file:
        json.dump(data, file, default=str)

def load_report_message_ids():
    """Загружает идентификаторы сообщений отчетов из файла."""
    global current_report_message_id, frozen_report_message_id, report_frozen
    
    try:
        with open("report_message_id.json", "r") as file:
            content = file.read()
            if not content:
                return
            data = json.loads(content)
            
            if data.get("current"):
                current_report_message_id = data["current"]["message_id"]
            
            if data.get("frozen"):
                frozen_report_message_id = data["frozen"]["message_id"]
            
            report_frozen = data.get("report_frozen", False)
            
    except (FileNotFoundError, json.JSONDecodeError, KeyError) as e:
        logger.warning(f"Не удалось загрузить данные отчетов: {e}")

def format_failure(failure):
    """Форматирует данные об аварии."""    
    
    description = extract_field(failure["fail_message_text"], "Комментарий: ") or ""
    start_time = extract_field(failure["fail_message_text"], "Начало: ") or ""
    restored_time = extract_restored_date(failure["done_message_text"], failure["done_message_date"])
    logger.info(f"Извлеченная дата восстановления: {restored_time}")
    reason = extract_field(failure["done_message_text"], "Причина: ") or "Выясняется"

    formatted_failure = f"Описание: {description}\n"
    formatted_failure += f"Начало инцидента: {start_time}\n"
    formatted_failure += f"Время регистрации: {parse_failure_date(failure['fail_message_date']).strftime('%d.%m.%Y %H:%M')}\n"
    formatted_failure += f"Окончание инцидента: {restored_time}\n"
    formatted_failure += f"Продолжительность: {calculate_duration(start_time, restored_time)}\n"
    formatted_failure += f"Причина: {reason}\n"

    return formatted_failure

def background_check_failures(chat_id):
    """Фоновая задача для проверки аварий и обновления текущего отчета."""
    global current_report_message_id, report_frozen
    
    while True:
        logger.info("Фоновая проверка аварий...")
        update_current_report(chat_id)
        threading.Event().wait(config.CHECK_FAILURES_INTERVAL)

def parse_failure_date(date_str):
    """Преобразует строку даты в объект datetime."""
    if not date_str:
        logger.warning("Пустая строка даты")
        return datetime.now()
    
    # Пробуем разные форматы
    formats = [
        "%d.%m.%Y %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%d.%m.%Y %H:%M:%S",
        "%Y-%m-%d %H:%M"
    ]
    
    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    
    logger.warning(f"Не удалось распарсить дату '{date_str}', использую текущее время")
    return datetime.now()

def extract_restored_date(done_message_text, done_message_date):
    """Извлекает дату восстановления из текста DONE."""
    restored_time = extract_field(done_message_text, "Восстановлено: ")
    planned_restored_time = extract_field(done_message_text, "Плановый срок восстановления: ")
    if restored_time:
        return restored_time
    elif planned_restored_time:
        return planned_restored_time
    else:
        return parse_failure_date(done_message_date).strftime('%d.%m.%Y %H:%M')

def generate_report(start_time=None, end_time=None, include_unclosed_from_previous=True):
    """Формирует отчет по авариям за указанный период."""
    if not start_time or not end_time:
        now = datetime.now()
        start_time = now.replace(hour=8, minute=0, second=0, microsecond=0)
        if now.hour < 8:
            start_time -= timedelta(days=1)
        end_time = now + timedelta(days=1)
    
    # Форматируем даты для заголовка
    end_for_title = start_time + timedelta(days=1)
    
    report = "Доброе утро\\!\n"
    report += "Отчет по значимым ИТ инцидентам *c 08:00 {} \\- 08:00 {}*\n\n".format(
        escape_markdown(start_time.strftime('%d.%m.%Y')), escape_markdown(end_for_title.strftime('%d.%m.%Y'))
    )

    with open("failures.json", "r", encoding="utf-8") as file:
        failures_data = json.load(file)
    
    logger.info(f"📊 Всего аварий в файле: {len(failures_data)}")
    logger.info(f"📅 Период отчета: {start_time.strftime('%d.%m.%Y %H:%M')} - {end_time.strftime('%d.%m.%Y %H:%M')}")
    
    # Фильтруем аварии по периоду
    filtered_failures = []
    transferred_failures = []  # Для перенесенных аварий
    
    for failure in failures_data:
        if not failure.get("fail_message_date"):
            failure["fail_message_date"] = datetime.now().strftime('%d.%m.%Y %H:%M')
        
        fail_time = parse_failure_date(failure["fail_message_date"])
        
        # Включаем аварии, которые начались в этом периоде
        if start_time <= fail_time < end_time:
            filtered_failures.append(failure)
            logger.info(f"✅ Включена авария из текущего периода: {failure['service_name']} ({fail_time.strftime('%d.%m.%Y %H:%M')})")
        
        # Включаем незакрытые аварии из предыдущего периода (если включена опция)
        elif include_unclosed_from_previous and failure["status"] != "closed":
            # Проверяем, началась ли авария до начала текущего периода
            if fail_time < start_time:
                # Это авария из предыдущего периода
                transferred_failures.append(failure)
                logger.info(f"🔄 Включена незакрытая авария из предыдущего периода: {failure['service_name']} (начало: {fail_time.strftime('%d.%m.%Y %H:%M')})")
    
    # Если есть перенесенные аварии, добавляем их в filtered_failures
    if transferred_failures:
        logger.info(f"📦 Перенесено {len(transferred_failures)} незакрытых аварий из предыдущего периода")
        filtered_failures.extend(transferred_failures)
    
    logger.info(f"📋 Итого в отчете: {len(filtered_failures)} аварий")
    
    closed_failures = [f for f in filtered_failures if f["status"] == "closed"]
    open_failures = [f for f in filtered_failures if f["status"] != "closed"]
    
    report += "Всего инцидентов: *{}*, закрытых *{}*, открытых *{}*\n\n".format(
        escape_markdown(str(len(filtered_failures))),
        escape_markdown(str(len(closed_failures))),
        escape_markdown(str(len(open_failures)))
    )
    
    # Если есть перенесенные аварии, добавляем примечание
    #if transferred_failures:
        #report += f"📌 *Примечание:* {len(transferred_failures)} аварий перенесены из предыдущего отчета\n\n"
    
    if open_failures:
        report += "*Открытые:*\n\n"
        for i, failure in enumerate(open_failures, start=1):
            fail_time = parse_failure_date(failure["fail_message_date"])
            
            # Проверяем, перенесенная ли это авария
            is_transferred = fail_time < start_time
            
            if is_transferred:
                report += f"🟠 *{i}\\. {escape_markdown(failure['service_name'])} \\(перенесена из предыдущего отчета\\)*\n"
            else:
                report += f"🟡 *{i}\\. {escape_markdown(failure['service_name'])}*\n"
            
            description = escape_markdown(extract_field(failure['fail_message_text'], 'Комментарий: ') or 'Нет данных')
            report += f"*Описание:* {description}\n"
            
            start_fail_time = extract_field(failure['fail_message_text'], 'Начало: ') or ''
            if start_fail_time:
                try:
                    formatted_start = parse_failure_date(start_fail_time).strftime('%d\\.%m\\.%Y %H\\:%M')
                except:
                    formatted_start = escape_markdown(start_fail_time)
            else:
                formatted_start = 'Н/Д'
            report += f"*Начало инцидента:* {formatted_start}\n"
            
            fail_date = failure.get('fail_message_date', '')
            if fail_date:
                try:
                    formatted_fail_date = parse_failure_date(fail_date).strftime('%d\\.%m\\.%Y %H\\:%M')
                except:
                    formatted_fail_date = escape_markdown(fail_date)
            else:
                formatted_fail_date = 'Н/Д'
            report += f"*Время регистрации:* {formatted_fail_date}\n"
            
            report += "*Окончание инцидента:* Н/Д\n"
            report += "*Продолжительность:* Н/Д\n"
            
            reason = extract_field(failure.get('done_message_text', ''), 'Причина: ') or 'Выясняется'
            if reason.lower() == "выясняется" or not reason:
                report += f"*Причина:* Выясняется в рамках массового сбоя {escape_markdown(failure.get('failure_id', 'Н/Д'))}\n\n"
            else:
                report += f"*Причина:* {escape_markdown(reason)}\n\n"

    if closed_failures:
        report += "*Закрытые:*\n\n"
        for i, failure in enumerate(closed_failures, start=1):
            report += f"✅ *{i}\\. {escape_markdown(failure['service_name'])}*\n"
            description = escape_markdown(extract_field(failure['fail_message_text'], 'Комментарий: ') or 'Нет данных')
            report += f"*Описание:* {description}\n"
            
            start_fail_time = extract_field(failure['fail_message_text'], 'Начало: ') or ''
            if start_fail_time:
                try:
                    formatted_start = parse_failure_date(start_fail_time).strftime('%d\\.%m\\.%Y %H\\:%M')
                except:
                    formatted_start = escape_markdown(start_fail_time)
            else:
                formatted_start = 'Н/Д'
            report += f"*Начало инцидента:* {formatted_start}\n"
            
            fail_date = failure.get('fail_message_date', '')
            if fail_date:
                try:
                    formatted_fail_date = parse_failure_date(fail_date).strftime('%d\\.%m\\.%Y %H\\:%M')
                except:
                    formatted_fail_date = escape_markdown(fail_date)
            else:
                formatted_fail_date = 'Н/Д'
            report += f"*Время регистрации:* {formatted_fail_date}\n"
            
            restored_time = extract_restored_date(failure.get('done_message_text', ''), failure.get('done_message_date', ''))
            report += f"*Окончание инцидента:* {escape_markdown(restored_time)}\n"
            
            duration = calculate_duration(start_fail_time, restored_time)
            report += f"*Продолжительность:* {escape_markdown(duration)}\n"
            
            reason = extract_field(failure.get('done_message_text', ''), 'Причина: ') or 'Выясняется'
            if reason.lower() == "выясняется" or not reason:
                report += f"*Причина:* Выясняется в рамках массового сбоя {escape_markdown(failure.get('failure_id', 'Н/Д'))}\n\n"
            else:
                report += f"*Причина:* {escape_markdown(reason)}\n\n"

    return report

def update_current_report(chat_id):
    """Обновляет текущий отчет (если он не заморожен)."""
    global current_report_message_id, report_frozen
    
    if report_frozen:
        logger.info("Отчет заморожен, обновление не выполняется.")
        return
    
    report = generate_report()
    
    if current_report_message_id:
        try:
            bot.edit_message_text(
                chat_id=chat_id,
                message_id=current_report_message_id,
                text=report,
                parse_mode='MarkdownV2'
            )
            save_report_message_ids()
        except telebot.apihelper.ApiTelegramException as e:
            if "message is not modified" in str(e):
                # Это не ошибка - просто отчет не изменился
                logger.debug("Отчет не изменился, обновление не требуется.")
            else:
                logger.warning(f"Не удалось обновить текущий отчет: {e}")
                # Создаем новый отчет
                sent_message = bot.send_message(chat_id, report, parse_mode='MarkdownV2')
                current_report_message_id = sent_message.message_id
                save_report_message_ids()
    else:
        # Если текущего отчета нет, создаем его
        sent_message = bot.send_message(chat_id, report, parse_mode='MarkdownV2')
        current_report_message_id = sent_message.message_id
        save_report_message_ids()

def calculate_duration(start_str, end_str):
    """Вычисляет продолжительность аварии в читаемом формате."""
    try:
        start_time = parse_failure_date(start_str)
        end_time = parse_failure_date(end_str)
        
        duration = end_time - start_time
        
        # Преобразуем в дни/часы/минуты
        total_seconds = duration.total_seconds()
        
        if total_seconds < 0:
            return "0 минут"
        
        days = int(total_seconds // 86400)
        hours = int((total_seconds % 86400) // 3600)
        minutes = int((total_seconds % 3600) // 60)
        
        result_parts = []
        if days > 0:
            result_parts.append(f"{days} д.")
        if hours > 0:
            result_parts.append(f"{hours} ч.")
        if minutes > 0 or not result_parts:
            result_parts.append(f"{minutes} мин.")
        
        return " ".join(result_parts)
        
    except Exception as e:
        logger.error(f"Ошибка при расчете длительности: {e}")
        return "неизвестно"

def load_excel_data(file_path):
    """Загружает данные из Excel-файла."""
    workbook = openpyxl.load_workbook(file_path)
    sheet = workbook.active

    chat_names = [sheet.cell(row=2, column=col_idx).value for col_idx in range(2, sheet.max_column + 1)]
    chat_names = [name.strip() for name in chat_names if name]

    services_to_chats = {}
    for row in sheet.iter_rows(min_row=3, max_col=sheet.max_column, values_only=True):
        service_name = row[0]
        if not service_name:
            continue
        service_name = service_name.strip().lower()
        service_chats = []
        for i, cell in enumerate(row[1:], start=2):
            if cell == '+':
                service_chats.append(chat_names[i - 2])
        services_to_chats[service_name] = service_chats
    
    return services_to_chats

# Загружаем данные из Excel
services_to_chats = load_excel_data(EXCEL_FILE_PATH)

def send_service_button(chat_id):
    """Отправляет сообщение с кнопками для выбора действия."""
    markup = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
    button_check = types.KeyboardButton(text="Проверить сервис")
    button_all_services = types.KeyboardButton(text="Все сервисы")
    button_report = types.KeyboardButton(text="Отчет для ДС")
    button_reporting = types.KeyboardButton(text="📊 Отчётность")
    button_export = types.KeyboardButton(text="📋 Экспорт участников")
    markup.add(button_check, button_all_services, button_report, button_reporting, button_export)
    bot.send_message(chat_id, "Выберите действие:", reply_markup=markup)


@bot.message_handler(commands=['telethon_status'])
def handle_telethon_status(message):
    """Показывает статус Telethon сессии"""
    try:
        async def check_status():
            try:
                # Пытаемся получить клиента
                client = await telethon_manager.get_client()
                status = "✅ Подключена"
                me = await client.get_me()
                user_info = f"Пользователь: {me.first_name or ''} {me.last_name or ''} (@{me.username or 'без username'})"
            except Exception as e:
                status = f"❌ Ошибка: {str(e)[:100]}"
                user_info = ""
            
            return f"<b>Статус Telethon сессии:</b>\n{status}\n{user_info}"
        
        import asyncio
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        status_text = loop.run_until_complete(check_status())
        loop.close()
        
        bot.reply_to(message, status_text, parse_mode='HTML')
        
    except Exception as e:
        bot.reply_to(message, f"❌ Ошибка проверки статуса: {str(e)[:100]}", parse_mode='HTML')

@bot.message_handler(commands=['telethon_reconnect'])
def handle_telethon_reconnect(message):
    """Переподключает Telethon сессию"""
    try:
        async def reconnect():
            # Отключаем старую сессию
            await telethon_manager.disconnect()
            # Подключаем заново
            success = await telethon_manager.connect()
            return success
        
        import asyncio
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        success = loop.run_until_complete(reconnect())
        loop.close()
        
        if success:
            bot.reply_to(message, "✅ Telethon сессия переподключена", parse_mode='HTML')
        else:
            bot.reply_to(message, "❌ Не удалось переподключить Telethon сессию", parse_mode='HTML')
            
    except Exception as e:
        bot.reply_to(message, f"❌ Ошибка переподключения: {str(e)[:100]}", parse_mode='HTML')

@bot.message_handler(commands=['services'])
def handle_services_command(message):
    """Обрабатывает команду /services и выводит список всех сервисов."""
    logger.info("Получена команда /services")

    services_list = []
    for services_combined in services_to_chats.keys():
        service_variants = [s.strip().lower() for s in services_combined.split(',')]
        services_list.extend(service_variants)

    services_list = sorted(set(services_list))
    response_message = "Все сервисы из таблицы:\n" + '\n'.join(f"📍 {service}" for service in services_list)

    bot.send_message(message.chat.id, response_message, parse_mode='HTML')    

@bot.message_handler(func=lambda message: message.text == "Проверить сервис")
def handle_service_button(message):
    """Обрабатывает нажатие на кнопку."""
    check_service_message_id = message.message_id
    sent_message = bot.send_message(message.chat.id, "Введите название сервиса:")
    bot.register_next_step_handler(message, handle_service_input, check_service_message_id, sent_message.message_id)

def handle_service_input(message, check_service_message_id, enter_service_message_id):
    """Обрабатывает ввод названия сервиса."""
    service_name = message.text.lower()
    logger.info(f"Обработка команды /service для сервиса: {service_name}")

    found_chats = {}
    for services_combined, chats in services_to_chats.items():
        service_variants = [s.strip().lower() for s in services_combined.split(',')]
        for service_variant in service_variants:
            if fuzz.partial_ratio(service_variant, service_name) > 80:
                found_chats[services_combined] = chats
                break

    if found_chats:
        response_message = f"Для сервиса <b>{service_name}</b> предусмотрено оповещение в чаты:\n\n"
        for services_combined, chats in found_chats.items():
            response_message += "\n".join(f"✅ {chat}" for chat in chats) + "\n\n"
    else:
        response_message = f"Сервис '<b>{service_name}</b>' не найден."

    try:
        bot.delete_message(message.chat.id, check_service_message_id)
    except:
        pass
    
    try:
        bot.delete_message(message.chat.id, enter_service_message_id)
    except:
        pass
    
    try:
        bot.delete_message(message.chat.id, message.message_id)
    except:
        pass

    bot.send_message(message.chat.id, response_message, parse_mode='HTML')

@bot.message_handler(func=lambda message: message.text == "Все сервисы")
def handle_all_services_button(message):
    """Обрабатывает нажатие на кнопку 'Все сервисы'."""
    logger.info("Получена команда 'Все сервисы'")

    services_list = []
    for services_combined in services_to_chats.keys():
        service_variants = [s.strip().lower() for s in services_combined.split(',')]
        services_list.extend(service_variants)

    services_list = sorted(set(services_list))
    response_message = "Все сервисы из таблицы:\n" + '\n'.join(f"📍 {service}" for service in services_list)

    bot.send_message(message.chat.id, response_message, parse_mode='HTML')    

@bot.message_handler(func=lambda message: message.text == "Отчет для ДС")
def handle_report_button(message):
    """Обрабатывает нажатие на кнопку 'Отчет для ДС'."""
    global report_frozen, frozen_report_message_id, current_report_message_id
    
    logger.info("Получена команда 'Отчет для ДС'")
    
    if report_frozen and frozen_report_message_id:
        # Если отчет заморожен, формируем ссылку на замороженный отчет
        chat_link_id = str(NOTIFICATION_CHAT_ID).replace("-100", "")
        message_link = f"https://t.me/c/{chat_link_id}/{frozen_report_message_id}"
        bot.send_message(message.chat.id, f"Отчет заморожен. Вы можете использовать его для отправки руководству: {message_link}")
        logger.info("Отчет заморожен, отправлена ссылка.")
    elif current_report_message_id:
        try:
            # Сначала обновляем отчет
            report = generate_report()
            
            # Проверяем длину сообщения (Telegram ограничивает 4096 символов)
            if len(report) > 4096:
                logger.warning(f"Отчет слишком длинный ({len(report)} символов). Обрезаем...")
                # Оставляем только начало и конец
                if len(report) > 4096:
                    # Ищем последний полный раздел
                    sections = report.split("\n\n")
                    trimmed_report = ""
                    for section in sections:
                        if len(trimmed_report + section + "\n\n") <= 4096:
                            trimmed_report += section + "\n\n"
                        else:
                            break
                    report = trimmed_report + "\n... (отчет обрезан из-за ограничений Telegram) ..."
            
            bot.edit_message_text(
                chat_id=NOTIFICATION_CHAT_ID,
                message_id=current_report_message_id,
                text=report,
                parse_mode='MarkdownV2'
            )
            save_report_message_ids()
            
            # Теперь формируем ссылку
            chat_link_id = str(NOTIFICATION_CHAT_ID).replace("-100", "")
            message_link = f"https://t.me/c/{chat_link_id}/{current_report_message_id}"
            bot.send_message(message.chat.id, f"✅ Отчет обновлен!\nСсылка на сообщение: {message_link}")
            logger.info("Отчет обновлен по запросу и отправлена ссылка.")
            
        except telebot.apihelper.ApiTelegramException as e:
            error_msg = str(e)
            if "message is not modified" in error_msg:
                # Отчет не изменился, просто отправляем ссылку
                chat_link_id = str(NOTIFICATION_CHAT_ID).replace("-100", "")
                message_link = f"https://t.me/c/{chat_link_id}/{current_report_message_id}"
                bot.send_message(message.chat.id, f"Отчет актуален. Ссылка на сообщение: {message_link}")
                logger.info("Отчет актуален, отправлена ссылка.")
            elif "Bad Request" in error_msg:
                logger.warning(f"Ошибка при обновлении отчета: {error_msg}")
                # Пытаемся получить текущий текст сообщения
                try:
                    chat_link_id = str(NOTIFICATION_CHAT_ID).replace("-100", "")
                    message_link = f"https://t.me/c/{chat_link_id}/{current_report_message_id}"
                    bot.send_message(message.chat.id, f"⚠️ Ошибка при обновлении. Ссылка на текущий отчет: {message_link}")
                except:
                    bot.send_message(message.chat.id, "⚠️ Ошибка при обновлении отчета.")
            else:
                logger.error(f"Неизвестная ошибка при обновлении отчета: {e}")
                bot.send_message(message.chat.id, "⚠️ Произошла ошибка при обновлении отчета.")
        except Exception as e:
            logger.error(f"Общая ошибка при обновлении отчета: {e}")
            bot.send_message(message.chat.id, "⚠️ Произошла ошибка при обновлении отчета.")
    else:
        # Если отчета нет, создаем новый
        try:
            report = generate_report()
            sent_message = bot.send_message(NOTIFICATION_CHAT_ID, report, parse_mode='MarkdownV2')
            current_report_message_id = sent_message.message_id
            save_report_message_ids()
            
            chat_link_id = str(NOTIFICATION_CHAT_ID).replace("-100", "")
            message_link = f"https://t.me/c/{chat_link_id}/{current_report_message_id}"
            bot.send_message(message.chat.id, f"✅ Создан новый отчет!\nСсылка на сообщение: {message_link}")
            logger.info("Создан новый отчет и отправлена ссылка.")
        except Exception as e:
            logger.error(f"Ошибка при создании отчета: {e}")
            bot.send_message(message.chat.id, "⚠️ Не удалось создать отчет.")

@bot.message_handler(func=lambda message: message.text == "📊 Отчётность")
def handle_reporting_button(message):
    """Обрабатывает нажатие на кнопку 'Отчётность'."""
    logger.info("Получена команда 'Отчётность'")
    
    # Очищаем предыдущие сообщения диалога
    user_id = message.chat.id
    messages_to_delete = dialog_manager.cleanup_dialog(user_id, keep_last_n=0)
    delete_messages(user_id, messages_to_delete)
    
    # Добавляем текущее сообщение пользователя
    dialog_manager.add_message(user_id, message.message_id)
    
    markup = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
    button_period = types.KeyboardButton(text="За период")
    button_services = types.KeyboardButton(text="По Сервисам")
    button_back = types.KeyboardButton(text="Назад")
    markup.add(button_period, button_services, button_back)
    
    sent_msg = bot.send_message(
        message.chat.id,
        "<b>📊 Отчётность</b>\n\nВыберите тип отчета:",
        reply_markup=markup,
        parse_mode='HTML'
    )
    
    # Добавляем сообщение бота в диалог
    dialog_manager.add_message(user_id, sent_msg.message_id)

# Обработчик для кнопки экспорта
@bot.message_handler(func=lambda message: message.text == "📋 Экспорт участников")
def handle_export_members(message):
    """Начинает процесс экспорта участников"""
    user_id = message.chat.id
    
    # Очищаем предыдущий диалог
    messages_to_delete = dialog_manager.clear_dialog(user_id)
    delete_messages(user_id, messages_to_delete)
    
    # Добавляем текущее сообщение
    dialog_manager.add_message(user_id, message.message_id)
    
    # Запрашиваем список чатов
    sent_msg = bot.send_message(
        message.chat.id,
        "🔄 Получаю список доступных чатов... Это может занять несколько секунд.",
        parse_mode='HTML'
    )
    
    dialog_manager.add_message(user_id, sent_msg.message_id)
    
    # Запускаем получение списка чатов в фоне
    threading.Thread(
        target=get_chat_list_background,
        args=(message.chat.id, sent_msg.message_id),
        daemon=True
    ).start()

def get_chat_list_background(chat_id, status_msg_id):
    """Фоновая задача для получения списка чатов через менеджер"""
    try:
        # Обновляем статус
        bot.edit_message_text(
            "🔄 Подключаюсь к Telegram через менеджер...",
            chat_id,
            status_msg_id,
            parse_mode='HTML'
        )
        
        try:
            # Получаем группы через менеджер (синхронно)
            groups = telethon_manager.get_chats()
            
            if not groups:
                bot.edit_message_text(
                    "❌ Не удалось получить список групп.<br>"
                    "Убедитесь, что аккаунт добавлен в нужные группы.",
                    chat_id,
                    status_msg_id,
                    parse_mode='HTML'
                )
                return
            
            # Сохраняем полные объекты в кэш
            global chat_list_cache, chat_list_cache_time
            chat_list_cache = groups
            chat_list_cache_time = datetime.now()
            
            # Формируем список для выбора
            response = "<b>📋 Список доступных чатов (через менеджер):</b>\n\n"
            for i, chat in enumerate(groups, 1):
                participants_info = ""
                if hasattr(chat, 'participants_count') and chat.participants_count:
                    participants_info = f" ({chat.participants_count} участ.)"
                
                safe_title = html.escape(chat.title) if hasattr(chat, 'title') and chat.title else "Без названия"
                response += f"{i}. <b>{safe_title}</b>{participants_info}\n"
            
            response += "\n📝 <b>Введите номер чата для экспорта</b> (например: <code>1</code>) или <code>отмена</code> для отмены."
            
            # Отправляем список
            bot.edit_message_text(
                response,
                chat_id,
                status_msg_id,
                parse_mode='HTML'
            )
            
        except Exception as e:
            logger.error(f"Ошибка получения списка чатов: {e}", exc_info=True)
            error_msg = html.escape(str(e)[:100])
            bot.edit_message_text(
                f"❌ Ошибка: {error_msg}",
                chat_id,
                status_msg_id,
                parse_mode='HTML'
            )
            
    except Exception as e:
        logger.error(f"Ошибка в get_chat_list_background: {e}", exc_info=True)
        error_msg = html.escape(str(e)[:100])
        bot.edit_message_text(
            f"❌ Ошибка: {error_msg}",
            chat_id,
            status_msg_id,
            parse_mode='HTML'
        )

# Обновляем функцию handle_chat_selection для HTML
@bot.message_handler(func=lambda message: message.text.isdigit() or message.text.lower() in ['отмена', 'назад'])
def handle_chat_selection(message):
    """Обрабатывает выбор чата по номеру"""
    user_id = message.chat.id
    
    if message.text.lower() in ['отмена', 'назад']:
        bot.reply_to(message, "❌ Экспорт отменен.")
        send_service_button(message.chat.id)
        return
    
    try:
        chat_number = int(message.text)
        
        # Проверяем кэш
        if not chat_list_cache:
            bot.reply_to(message, "❌ Список чатов устарел. Начните заново.")
            send_service_button(message.chat.id)
            return
        
        if chat_number < 1 or chat_number > len(chat_list_cache):
            bot.reply_to(message, f"❌ Неверный номер. Выберите от 1 до {len(chat_list_cache)}")
            return
        
        # Получаем выбранный чат
        selected_chat = chat_list_cache[chat_number - 1]
        
        # Отправляем подтверждение с улучшенным меню
        markup = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
        button_yes = types.KeyboardButton(text="✅ Да, экспортировать")
        button_no = types.KeyboardButton(text="❌ Нет, отмена")
        button_back = types.KeyboardButton(text="↩️ Выбрать другой чат")
        markup.add(button_yes, button_no, button_back)
        
        # Безопасное форматирование для HTML
        safe_title = html.escape(selected_chat.title) if hasattr(selected_chat, 'title') and selected_chat.title else "Без названия"
        participants_info = ""
        if hasattr(selected_chat, 'participants_count') and selected_chat.participants_count:
            participants_info = f"\n👥 Участников: {selected_chat.participants_count}"
        
        sent_msg = bot.send_message(
            message.chat.id,
            f"<b>📋 Подтверждение экспорта</b>\n\n"
            f"💬 Чат: <b>{safe_title}</b>"
            f"{participants_info}\n\n"
            f"📤 Экспортировать всех участников в CSV?",
            reply_markup=markup,
            parse_mode='HTML'
        )
        
        # Сохраняем выбранный чат для следующего шага
        dialog_manager.add_message(user_id, message.message_id)
        dialog_manager.add_message(user_id, sent_msg.message_id)
        
        # Регистрируем следующий шаг - передаем ПОЛНЫЙ ОБЪЕКТ чата
        bot.register_next_step_handler(
            message, 
            lambda msg: handle_export_confirmation(msg, selected_chat)
        )
        
    except ValueError:
        bot.reply_to(message, "❌ Пожалуйста, введите корректный номер.")
    except Exception as e:
        logger.error(f"Ошибка выбора чата: {e}", exc_info=True)
        error_msg = html.escape(str(e)[:100])
        bot.reply_to(message, f"❌ Ошибка: {error_msg}", parse_mode='HTML')

@bot.message_handler(func=lambda message: message.text == "↩️ Выбрать другой чат")
def handle_choose_another_chat(message):
    """Возвращает к выбору чата"""
    handle_export_again(message)  # Используем ту же логику

# Обработчик выбора чата по номеру
def handle_export_confirmation(message, target_chat):
    """Обрабатывает подтверждение экспорта"""
    if message.text == "❌ Нет, отмена":
        bot.reply_to(message, "❌ Экспорт отменен.")
        send_service_button(message.chat.id)
        return
    
    if message.text != "✅ Да, экспортировать":
        bot.reply_to(message, "❌ Неверный ответ. Операция отменена.")
        send_service_button(message.chat.id)
        return
    
    # Запускаем экспорт в фоне
    user_id = message.chat.id
    
    # Удаляем сообщение с кнопками
    try:
        bot.delete_message(message.chat.id, message.message_id)
    except:
        pass
    
    # Отправляем сообщение о начале экспорта
    chat_title = target_chat.title if hasattr(target_chat, 'title') and target_chat.title else "Без названия"
    safe_title = html.escape(chat_title)
    status_msg = bot.send_message(
        message.chat.id,
        f"🔄 Начинаю экспорт участников из чата:\n<b>{safe_title}</b>\n\n"
        f"⏳ Это может занять некоторое время...",
        parse_mode='HTML'
    )
    
    # ЗДЕСЬ ВАЖНО: передаем target_chat (полный объект), а не его ID
    threading.Thread(
        target=export_members_background,  # Используем исправленную функцию
        args=(message.chat.id, status_msg.message_id, target_chat),
        daemon=True
    ).start()


def export_members_background(user_chat_id, status_msg_id, target_chat):
    """Фоновая задача для экспорта участников через менеджер сессий"""
    try:
        # Получаем название чата для сообщений
        chat_title = target_chat.title if hasattr(target_chat, 'title') and target_chat.title else "Без названия"
        
        # Обновляем статус - ПЕРВЫЙ ЭТАП
        bot.edit_message_text(
            f"🔄 Подключаюсь к Telegram через менеджер...",
            user_chat_id,
            status_msg_id,
            parse_mode='HTML'
        )
        
        try:
            # 1. Обновляем статус - подключение
            bot.edit_message_text(
                f"🔄 Получаю участников из '{html.escape(chat_title)}'...",
                user_chat_id,
                status_msg_id,
                parse_mode='HTML'
            )
            
            # 2. ПОЛУЧАЕМ УЧАСТНИКОВ через менеджер (синхронно)
            all_participants, total, participants_count = telethon_manager.export_chat_members(target_chat)
            
            # 3. Обновляем статус - формирование файла
            bot.edit_message_text(
                f"✅ Найдено {total} участников\n🔄 Формирую CSV файл...",
                user_chat_id,
                status_msg_id,
                parse_mode='HTML'
            )
            
            # 4. СОЗДАЕМ РЕАЛЬНЫЙ CSV ФАЙЛ
            output = io.StringIO()
            writer = csv.writer(output, delimiter=',', lineterminator="\n")
            writer.writerow(['username', 'name', 'group'])
            
            for user in all_participants:
                username = user.username if user.username else ""
                first_name = user.first_name if user.first_name else ""
                last_name = user.last_name if user.last_name else ""
                name = (first_name + ' ' + last_name).strip()
                writer.writerow([username, name, chat_title])
            
            csv_data = output.getvalue().encode('utf-8')
            
            # 5. Отправляем файл
            bot.delete_message(user_chat_id, status_msg_id)
            
            # Генерируем имя файла
            safe_title = "".join(c for c in chat_title if c.isalnum() or c in (' ', '_')).rstrip()
            filename = f"{safe_title}_участники_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
            
            # Форматируем сообщение
            safe_chat_title = html.escape(chat_title)
            caption = (
                f"📋 <b>Экспорт участников чата</b>\n"
                f"👥 Чат: {safe_chat_title}\n"
                f"📊 Всего участников: {participants_count}\n"
                f"📅 Дата: {datetime.now().strftime('%d.%m.%Y %H:%M')}"
            )
            
            # Отправляем РЕАЛЬНЫЙ файл
            bot.send_document(
                chat_id=user_chat_id,
                document=(filename, io.BytesIO(csv_data)),
                caption=caption,
                parse_mode='HTML'
            )
            
            logger.info(f"✅ Успешно экспортировано {total} участников из чата {chat_title}")
            
            # 6. ПОСЛЕ УСПЕШНОГО ЭКСПОРТА - ПРЕДЛАГАЕМ ДАЛЬНЕЙШИЕ ДЕЙСТВИЯ
            send_export_complete_menu(user_chat_id, chat_title)
            
        except ValueError as e:
            # Если не найдено участников
            error_msg = html.escape(str(e))
            bot.edit_message_text(
                f"❌ {error_msg}",
                user_chat_id,
                status_msg_id,
                parse_mode='HTML'
            )
            logger.warning(f"Не найдено участников: {e}")
            
            # ПРЕДЛАГАЕМ МЕНЮ ПОСЛЕ ОШИБКИ
            send_export_error_menu(user_chat_id)
            
        except Exception as e:
            logger.error(f"Ошибка экспорта: {e}", exc_info=True)
            error_msg = html.escape(str(e)[:200])
            bot.edit_message_text(
                f"❌ Ошибка экспорта: {error_msg}",
                user_chat_id,
                status_msg_id,
                parse_mode='HTML'
            )
            
            # ПРЕДЛАГАЕМ МЕНЮ ПОСЛЕ ОШИБКИ
            send_export_error_menu(user_chat_id)
            
    except Exception as e:
        logger.error(f"Критическая ошибка в export_members_background: {e}", exc_info=True)
        error_msg = html.escape(str(e)[:100])
        try:
            bot.edit_message_text(
                f"❌ Критическая ошибка: {error_msg}",
                user_chat_id,
                status_msg_id,
                parse_mode='HTML'
            )
        except:
            bot.send_message(
                user_chat_id,
                f"❌ Критическая ошибка: {error_msg}",
                parse_mode='HTML'
            )
        
        # ПРЕДЛАГАЕМ МЕНЮ ПОСЛЕ КРИТИЧЕСКОЙ ОШИБКИ
        send_export_error_menu(user_chat_id)

def send_export_complete_menu(chat_id, chat_title=None):
    """Отправляет меню после успешного экспорта"""
    markup = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
    
    # Опции после успешного экспорта
    button_export_again = types.KeyboardButton(text="📋 Экспорт другого чата")
    button_main_menu = types.KeyboardButton(text="🏠 Главное меню")
    
    markup.add(button_export_again, button_main_menu)
    
    message_text = "✅ <b>Экспорт завершен успешно!</b>"
    if chat_title:
        message_text += f"\n\nЧат: <b>{html.escape(chat_title)}</b>"
    message_text += "\n\nВыберите дальнейшее действие:"
    
    bot.send_message(
        chat_id,
        message_text,
        reply_markup=markup,
        parse_mode='HTML'
    )

def send_export_error_menu(chat_id):
    """Отправляет меню после ошибки экспорта"""
    markup = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
    
    button_try_again = types.KeyboardButton(text="🔄 Попробовать снова")
    button_choose_another = types.KeyboardButton(text="📋 Выбрать другой чат")
    button_main_menu = types.KeyboardButton(text="🏠 Главное меню")
    
    markup.add(button_try_again, button_choose_another, button_main_menu)
    
    bot.send_message(
        chat_id,
        "⚠️ <b>Экспорт не завершен</b>\n\nВыберите дальнейшее действие:",
        reply_markup=markup,
        parse_mode='HTML'
    )


@bot.message_handler(func=lambda message: message.text in [
    "📋 Экспорт другого чата", 
    "🔄 Попробовать снова",
    "📋 Выбрать другой чат"
])
def handle_export_again(message):
    """Обрабатывает запрос на повторный экспорт"""
    user_id = message.chat.id
    
    # Очищаем предыдущий диалог
    messages_to_delete = dialog_manager.clear_dialog(user_id)
    delete_messages(user_id, messages_to_delete)
    
    # Добавляем текущее сообщение
    dialog_manager.add_message(user_id, message.message_id)
    
    # Начинаем процесс заново
    sent_msg = bot.send_message(
        message.chat.id,
        "🔄 Получаю обновленный список чатов...",
        parse_mode='HTML'
    )
    
    dialog_manager.add_message(user_id, sent_msg.message_id)
    
    # Запускаем получение списка чатов в фоне
    threading.Thread(
        target=get_chat_list_background,
        args=(message.chat.id, sent_msg.message_id),
        daemon=True
    ).start()

@bot.message_handler(func=lambda message: message.text == "🏠 Главное меню")
def handle_main_menu_return(message):
    """Возвращает в главное меню"""
    user_id = message.chat.id
    
    # Очищаем весь диалог
    messages_to_delete = dialog_manager.clear_dialog(user_id)
    delete_messages(user_id, messages_to_delete)
    
    # Возвращаем в главное меню
    send_service_button(message.chat.id)
    
    # Добавляем сообщение пользователя
    dialog_manager.add_message(user_id, message.message_id)

@bot.message_handler(func=lambda message: message.text == "🔄 Обновить список чатов")
def handle_refresh_chats(message):
    """Очищает кэш списка чатов"""
    global chat_list_cache, chat_list_cache_time
    chat_list_cache = []
    chat_list_cache_time = None
    
    bot.reply_to(message, "✅ Кэш списка чатов очищен. Начните экспорт заново.")
    send_service_button(message.chat.id)

def generate_period_report(chat_id, start_date, end_date, period_text):
    """Генерирует и отправляет отчет за указанный период."""
    try:
        logger.info(f"Генерация отчета за период: {start_date} - {end_date}")
        
        # Загружаем данные
        with open("failures.json", "r", encoding="utf-8") as file:
            failures_data = json.load(file)
        
        # Фильтруем аварии (включая открытые из прошлого)
        filtered_failures = []
        
        for failure in failures_data:
            try:
                fail_time = parse_failure_date(failure["fail_message_date"])
                
                # Аварии из периода
                if start_date <= fail_time <= end_date:
                    filtered_failures.append(failure)
                # Открытые аварии из прошлого
                elif failure["status"] != "closed" and fail_time < start_date:
                    filtered_failures.append(failure)
            except:
                continue
        
        # Формируем отчет
        if not filtered_failures:
            report = f"<b>📊 Отчет за {period_text}</b>\n\n❌ <b>Аварий не зафиксировано</b>"
        else:
            closed = len([f for f in filtered_failures if f["status"] == "closed"])
            open_count = len([f for f in filtered_failures if f["status"] != "closed"])
            
            report = f"<b>📊 Отчет за {period_text}</b>\n\n"
            report += f"<b>📅 Период:</b> {start_date.strftime('%d.%m.%Y')} - {end_date.strftime('%d.%m.%Y')}\n"
            report += f"<b>📈 Всего аварий:</b> {len(filtered_failures)}\n"
            report += f"<b>✅ Закрыто:</b> {closed}\n"
            report += f"<b>🟡 Открыто:</b> {open_count}\n\n"
            
            # Статистика по сервисам
            services_summary = {}
            for failure in filtered_failures:
                service = failure.get("service_name", "Неизвестный сервис")
                services_summary[service] = services_summary.get(service, 0) + 1
            
            if services_summary:
                report += "<b>📋 Статистика по сервисам:</b>\n\n"
                for service, count in sorted(services_summary.items(), key=lambda x: x[1], reverse=True)[:10]:
                    report += f"• <b>{html.escape(service)}</b>: {count} аварий\n"
        
        # Отправляем
        bot.send_message(chat_id, report, parse_mode='HTML')
        send_back_option(chat_id)
        
    except Exception as e:
        logger.error(f"Ошибка: {e}")
        bot.send_message(chat_id, f"❌ Ошибка: {html.escape(str(e)[:100])}")
        send_back_option(chat_id)

def handle_period_selection(message, report_type):
    """Обрабатывает выбор периода для отчета."""
    
    user_id = message.chat.id
    
    if message.text == "Назад":
        # Удаляем текущее сообщение пользователя
        try:
            bot.delete_message(user_id, message.message_id)
        except:
            pass
        
        # Возвращаем к выбору типа отчета
        handle_reporting_button(message)
        return
    
    period = message.text
    chat_id = message.chat.id
    
    logger.info(f"Выбран период '{period}' для отчета типа '{report_type}'")
    
    # Удаляем сообщение с кнопками периода
    messages_to_delete = dialog_manager.cleanup_dialog(user_id, keep_last_n=1)
    delete_messages(user_id, messages_to_delete)
    
    # Добавляем сообщение пользователя
    dialog_manager.add_message(user_id, message.message_id)
    
    # Определяем даты в зависимости от периода
    now = datetime.now()
    
    if period == "Сегодня":
        start_date = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end_date = now.replace(hour=23, minute=59, second=59, microsecond=999999)
        period_text = "сегодня"
        
    elif period == "Вчера":
        start_date = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        end_date = (now - timedelta(days=1)).replace(hour=23, minute=59, second=59, microsecond=999999)
        period_text = "вчера"
        
    elif period == "3 дня":
        start_date = (now - timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
        end_date = now.replace(hour=23, minute=59, second=59, microsecond=999999)
        period_text = "последние 3 дня"
        
    elif period == "Неделя":
        start_date = (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        end_date = now.replace(hour=23, minute=59, second=59, microsecond=999999)
        period_text = "последнюю неделю"
        
    elif period == "Месяц":
        start_date = (now - timedelta(days=30)).replace(hour=0, minute=0, second=0, microsecond=0)
        end_date = now.replace(hour=23, minute=59, second=59, microsecond=999999)
        period_text = "последний месяц"
        
    elif period == "В ручную":
        # Запрашиваем ввод дат вручную
        sent_msg = bot.send_message(
            chat_id,
            "<b>📝 Введите диапазон дат</b>\n\nФормат: <code>ДД.ММ.ГГГГ - ДД.ММ.ГГГГ</code>\nПример: <code>16.12.2025 - 18.12.2025</code>",
            parse_mode='HTML'
        )
        
        # Добавляем сообщение бота
        dialog_manager.add_message(user_id, sent_msg.message_id)
        
        bot.register_next_step_handler(message, handle_custom_date_range, report_type)
        return
    
    else:
        sent_msg = bot.send_message(chat_id, "Неизвестный период. Попробуйте снова.")
        
        # Добавляем сообщение бота
        dialog_manager.add_message(user_id, sent_msg.message_id)
        
        handle_reporting_button(message)
        return
    
    # Генерируем отчет в зависимости от типа
    if report_type == "period":
        generate_period_report(chat_id, start_date, end_date, period_text)
    elif report_type == "services":
        # Для отчета по сервисам сначала запрашиваем сервис
        ask_service_for_report(chat_id, start_date, end_date, period_text)

def handle_service_report(message, start_date, end_date, period_text):
    """Генерирует отчет по конкретному сервису."""
    
    if message.text == "Назад":
        handle_reporting_button(message)
        return
    
    service_name = message.text.strip().lower()
    logger.info(f"Генерация отчета для сервиса '{service_name}' за период {period_text}")
    
    try:
        # Загружаем данные об авариях
        with open("failures.json", "r", encoding="utf-8") as file:
            failures_data = json.load(file)
        
        # Фильтруем аварии по сервису и статусу
        filtered_failures = []
        
        for failure in failures_data:
            try:
                failure_service = failure.get("service_name", "").lower()
                
                # Проверяем соответствие сервиса
                if not (service_name in failure_service or 
                       fuzz.partial_ratio(service_name, failure_service) > 70):
                    continue
                
                fail_time = parse_failure_date(failure["fail_message_date"])
                
                # 1. Аварии, которые начались в выбранном периоде
                if start_date <= fail_time <= end_date:
                    filtered_failures.append(failure)
                
                # 2. ОТКРЫТЫЕ аварии, которые начались до периода, но еще не закрыты
                elif failure["status"] != "closed" and fail_time < start_date:
                    filtered_failures.append(failure)
                    
            except:
                continue
        
        # Формируем отчет в HTML
        if not filtered_failures:
            report = f"<b>📊 Отчет по сервису за {period_text}</b>\n\n"
            report += f"<b>🔍 Сервис:</b> {html.escape(service_name)}\n"
            report += f"<b>📅 Период:</b> {start_date.strftime('%d.%m.%Y')} - {end_date.strftime('%d.%m.%Y')}\n\n"
            report += "❌ <b>Аварий не зафиксировано</b>"
        else:
            closed_count = len([f for f in filtered_failures if f["status"] == "closed"])
            open_count = len([f for f in filtered_failures if f["status"] != "closed"])
            
            # Находим точное название сервиса
            exact_service_name = filtered_failures[0].get("service_name", service_name)
            
            report = f"<b>📊 Отчет по сервису за {period_text}</b>\n\n"
            report += f"<b>🔧 Сервис:</b> {html.escape(exact_service_name)}\n"
            report += f"<b>📅 Период:</b> {start_date.strftime('%d.%m.%Y')} - {end_date.strftime('%d.%m.%Y')}\n"
            report += f"<b>📈 Всего аварий:</b> {len(filtered_failures)}\n"
            report += f"<b>✅ Закрыто:</b> {closed_count}\n"
            report += f"<b>🟡 Открыто:</b> {open_count}\n\n"
            
            # Сортируем: сначала открытые, потом закрытые
            open_failures = [f for f in filtered_failures if f["status"] != "closed"]
            closed_failures = [f for f in filtered_failures if f["status"] == "closed"]
            
            # Сортируем открытые по дате начала (сначала старые)
            open_failures.sort(key=lambda x: parse_failure_date(x["fail_message_date"]))
            # Сортируем закрытые по дате закрытия (сначала новые)
            closed_failures.sort(key=lambda x: parse_failure_date(x.get("done_message_date", x["fail_message_date"])), reverse=True)
            
            # Открытые аварии
            if open_failures:
                report += "<b>🟡 ОТКРЫТЫЕ АВАРИИ:</b>\n\n"
                
                for i, failure in enumerate(open_failures, 1):
                    fail_time = parse_failure_date(failure["fail_message_date"])
                    
                    report += f"{i}. 🟡 <b>{fail_time.strftime('%d.%m.%Y %H:%M')}</b>\n"
                    
                    # Описание
                    description = extract_field(failure['fail_message_text'], 'Комментарий: ') or ''
                    if description:
                        short_desc = (description[:100] + "...") if len(description) > 100 else description
                        report += f"   📝 {html.escape(short_desc)}\n"
                    
                    # Длительность открытия
                    days_open = (datetime.now() - fail_time).days
                    if days_open > 0:
                        report += f"   ⏳ <b>Открыта:</b> {days_open} дней\n"
                    
                    # Последнее обновление
                    if failure.get("updates"):
                        last_update = failure["updates"][-1]["updates_message_date"]
                        last_update_time = parse_failure_date(last_update)
                        report += f"   🔄 <b>Последнее обновление:</b> {last_update_time.strftime('%d.%m.%Y %H:%M')}\n"
                    
                    report += "\n"
            
            # Закрытые аварии
            if closed_failures:
                report += "<b>✅ ЗАКРЫТЫЕ АВАРИИ:</b>\n\n"
                
                for i, failure in enumerate(closed_failures, 1):
                    fail_time = parse_failure_date(failure["fail_message_date"])
                    
                    report += f"{i}. ✅ <b>{fail_time.strftime('%d.%m.%Y %H:%M')}</b>\n"
                    
                    # Описание
                    description = extract_field(failure['fail_message_text'], 'Комментарий: ') or ''
                    if description:
                        short_desc = (description[:80] + "...") if len(description) > 80 else description
                        report += f"   📝 {html.escape(short_desc)}\n"
                    
                    # Время восстановления
                    restored_time = extract_restored_date(failure.get('done_message_text', ''), 
                                                         failure.get('done_message_date', ''))
                    if restored_time:
                        restored_dt = parse_failure_date(restored_time)
                        report += f"   🕒 <b>Восстановление:</b> {restored_dt.strftime('%d.%m.%Y %H:%M')}\n"
                        
                        # Длительность аварии
                        duration = calculate_duration(fail_time.strftime('%d.%m.%Y %H:%M'), 
                                                     restored_dt.strftime('%d.%m.%Y %H:%M'))
                        report += f"   ⏱️ <b>Длительность:</b> {html.escape(duration)}\n"
                    
                    # Причина
                    reason = extract_field(failure.get('done_message_text', ''), 'Причина: ') or ''
                    if reason and reason.lower() != "выясняется":
                        report += f"   🔍 <b>Причина:</b> {html.escape(reason[:50])}\n"
                    
                    report += "\n"
            
            # Статистика по времени суток
            if len(filtered_failures) > 1:
                hour_distribution = {}
                for failure in filtered_failures:
                    fail_time = parse_failure_date(failure["fail_message_date"])
                    hour = fail_time.hour
                    hour_distribution[hour] = hour_distribution.get(hour, 0) + 1
                
                sorted_hours = sorted(hour_distribution.items(), key=lambda x: x[1], reverse=True)
                
                if sorted_hours:
                    report += "<b>📈 Статистика по времени суток:</b>\n\n"
                    for hour, count in sorted_hours[:5]:
                        report += f"• <b>{hour:02d}:00-{hour:02d}:59</b>: {count} аварий\n"
        
        # Отправляем отчет
        bot.send_message(message.chat.id, report, parse_mode='HTML')
        
        # Предлагаем вернуться
        send_back_option(message.chat.id)
        
    except Exception as e:
        logger.error(f"Ошибка при генерации отчета по сервису: {e}")
        error_msg = html.escape(str(e)[:100])
        bot.send_message(message.chat.id, f"❌ Ошибка при генерации отчета: {error_msg}")
        send_back_option(message.chat.id)

def get_failure_status_info(failure, start_date=None):
    """
    Возвращает информацию о статусе аварии.
    
    Args:
        failure: Данные аварии
        start_date: Начало отчетного периода (для определения переноса)
    
    Returns:
        dict: Информация о статусе
    """
    try:
        fail_time = parse_failure_date(failure["fail_message_date"])
        
        status_info = {
            "is_open": failure["status"] != "closed",
            "is_closed": failure["status"] == "closed",
            "start_time": fail_time,
            "is_transferred": False,
            "days_open": 0
        }
        
        # Проверяем, перенесенная ли это авария
        if start_date and status_info["is_open"] and fail_time < start_date:
            status_info["is_transferred"] = True
        
        # Считаем дни открытия для открытых аварий
        if status_info["is_open"]:
            status_info["days_open"] = (datetime.now() - fail_time).days
        
        return status_info
        
    except Exception as e:
        logger.error(f"Ошибка при определении статуса аварии: {e}")
        return {
            "is_open": True,
            "is_closed": False,
            "start_time": datetime.now(),
            "is_transferred": False,
            "days_open": 0
        }
        
def handle_custom_date_range(message, report_type):
    """Обрабатывает ввод дат вручную."""
    
    if message.text == "Назад":
        handle_reporting_button(message)
        return
    
    try:
        # Парсим введенный диапазон
        date_range = message.text.split('-')
        if len(date_range) != 2:
            raise ValueError("Неправильный формат")
        
        start_str = date_range[0].strip()
        end_str = date_range[1].strip()
        
        # Парсим даты
        start_date = datetime.strptime(start_str, "%d.%m.%Y").replace(hour=0, minute=0, second=0, microsecond=0)
        end_date = datetime.strptime(end_str, "%d.%m.%Y").replace(hour=23, minute=59, second=59, microsecond=999999)
        
        # Проверяем, что начальная дата раньше конечной
        if start_date > end_date:
            raise ValueError("Начальная дата должна быть раньше конечной")
        
        period_text = f"{start_str} по {end_str}"
        
        # Генерируем отчет
        if report_type == "period":
            generate_period_report(message.chat.id, start_date, end_date, period_text)
        elif report_type == "services":
            ask_service_for_report(message.chat.id, start_date, end_date, period_text)
            
    except ValueError as e:
        logger.error(f"Ошибка при парсинге дат: {e}")
        error_msg = html.escape(str(e))
        bot.send_message(
            message.chat.id,
            f"❌ Ошибка при обработке дат: {error_msg}\n\nПопробуйте снова. Формат: <code>ДД.ММ.ГГГГ - ДД.ММ.ГГГГ</code>",
            parse_mode='HTML'
        )
        handle_reporting_button(message)
    except Exception as e:
        logger.error(f"Ошибка при обработке ручного ввода: {e}")
        error_msg = html.escape(str(e)[:100])
        bot.send_message(message.chat.id, f"❌ Произошла ошибка: {error_msg}")
        handle_reporting_button(message)

def send_back_option(chat_id):
    """Отправляет кнопку для возврата в главное меню."""
    markup = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
    button_back = types.KeyboardButton(text="Назад")
    markup.add(button_back)
    
    bot.send_message(
        chat_id,
        "🔙 Для возврата в главное меню нажмите 'Назад'",
        reply_markup=markup
    )

@bot.message_handler(func=lambda message: message.text == "Назад")
def handle_back_button(message):
    """Обрабатывает нажатие на кнопку 'Назад'."""
    user_id = message.chat.id
    
    # Полностью очищаем диалог отчетности
    messages_to_delete = dialog_manager.clear_dialog(user_id)
    delete_messages(user_id, messages_to_delete)
    
    # Возвращаем в главное меню
    send_service_button(message.chat.id)
    
    # Добавляем сообщение пользователя и новое меню
    dialog_manager.add_message(user_id, message.message_id)
    
@bot.message_handler(func=lambda message: message.text == "За период")
def handle_period_report(message):
    """Обрабатывает выбор отчета за период."""
    logger.info("Выбран отчет 'За период'")
    
    user_id = message.chat.id
    
    # Удаляем предыдущие сообщения, оставляя только текущее
    messages_to_delete = dialog_manager.keep_only_last(user_id, message.message_id)
    delete_messages(user_id, messages_to_delete)
    
    markup = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
    button_today = types.KeyboardButton(text="Сегодня")
    button_yesterday = types.KeyboardButton(text="Вчера")
    button_3days = types.KeyboardButton(text="3 дня")
    button_week = types.KeyboardButton(text="Неделя")
    button_month = types.KeyboardButton(text="Месяц")
    button_custom = types.KeyboardButton(text="В ручную")
    button_back = types.KeyboardButton(text="Назад")
    markup.add(button_today, button_yesterday, button_3days, button_week, button_month, button_custom, button_back)
    
    sent_msg = bot.send_message(
        message.chat.id,
        "📅 <b>Отчет за период</b>\n\nЗа какой период хотите получить отчет?",
        reply_markup=markup,
        parse_mode='HTML'
    )
    
    # Добавляем сообщение бота
    dialog_manager.add_message(user_id, sent_msg.message_id)
    
    # Сохраняем тип отчета для дальнейшей обработки
    bot.register_next_step_handler(message, handle_period_selection, "period")

@bot.message_handler(func=lambda message: message.text == "По Сервисам")
def handle_services_report(message):
    """Обрабатывает выбор отчета по сервисам."""
    logger.info("Выбран отчет 'По Сервисам'")
    
    user_id = message.chat.id
    
    # Удаляем предыдущие сообщения, оставляя только текущее
    messages_to_delete = dialog_manager.keep_only_last(user_id, message.message_id)
    delete_messages(user_id, messages_to_delete)
    
    markup = types.ReplyKeyboardMarkup(one_time_keyboard=True, resize_keyboard=True)
    button_today = types.KeyboardButton(text="Сегодня")
    button_yesterday = types.KeyboardButton(text="Вчера")
    button_3days = types.KeyboardButton(text="3 дня")
    button_week = types.KeyboardButton(text="Неделя")
    button_month = types.KeyboardButton(text="Месяц")
    button_custom = types.KeyboardButton(text="В ручную")
    button_back = types.KeyboardButton(text="Назад")
    markup.add(button_today, button_yesterday, button_3days, button_week, button_month, button_custom, button_back)
    
    sent_msg = bot.send_message(
        message.chat.id,
        "🔧 <b>Отчет по сервисам</b>\n\nЗа какой период хотите получить отчет?",
        reply_markup=markup,
        parse_mode='HTML'
    )
    
    # Добавляем сообщение бота
    dialog_manager.add_message(user_id, sent_msg.message_id)
    
    # Сохраняем тип отчета для дальнейшей обработки
    bot.register_next_step_handler(message, handle_period_selection, "services")

def ask_service_for_report(chat_id, start_date, end_date, period_text):
    """Запрашивает сервис для отчета по сервисам."""
    
    user_id = chat_id
    
    # Загружаем список всех сервисов
    services_list = []
    for services_combined in services_to_chats.keys():
        service_variants = [s.strip().lower() for s in services_combined.split(',')]
        services_list.extend(service_variants)
    
    services_list = sorted(set(services_list))
    
    # Удаляем предыдущие сообщения, оставляя только последнее
    messages_to_delete = dialog_manager.cleanup_dialog(user_id, keep_last_n=1)
    delete_messages(user_id, messages_to_delete)
    
    # Отправляем сообщение с просьбой ввести сервис (HTML)
    sent_msg = bot.send_message(
        chat_id,
        f"🔍 <b>Введите название сервиса для отчета</b>\n\n"
        f"Период: {period_text}\n"
        f"Формат: <code>название сервиса</code>\n"
        f"Пример: <code>CRM</code> или <code>ЕЛК</code>\n\n"
        f"<b>Доступные сервисы:</b>\n{', '.join(services_list[:10])}...",
        parse_mode='HTML'
    )
    
    # Добавляем сообщение бота
    dialog_manager.add_message(user_id, sent_msg.message_id)
    
    # Регистрируем следующий шаг
    bot.register_next_step_handler_by_chat_id(
        chat_id, 
        lambda msg: handle_service_report(msg, start_date, end_date, period_text)
    )

def handle_service_report(message, start_date, end_date, period_text):
    """Генерирует отчет по конкретному сервису."""
    
    if message.text == "Назад":
        handle_reporting_button(message)
        return
    
    service_name = message.text.strip().lower()
    logger.info(f"Генерация отчета для сервиса '{service_name}' за период {period_text}")
    
    try:
        # Загружаем данные об авариях
        with open("failures.json", "r", encoding="utf-8") as file:
            failures_data = json.load(file)
        
        # Фильтруем аварии по периоду и сервису
        filtered_failures = []
        for failure in failures_data:
            try:
                fail_time = parse_failure_date(failure["fail_message_date"])
                if start_date <= fail_time <= end_date:
                    # Проверяем соответствие сервиса
                    failure_service = failure.get("service_name", "").lower()
                    if (service_name in failure_service or 
                        fuzz.partial_ratio(service_name, failure_service) > 70):
                        filtered_failures.append(failure)
            except:
                continue
        
        # Формируем отчет в HTML
        if not filtered_failures:
            report = f"<b>📊 Отчет по сервису за {period_text}</b>\n\n"
            report += f"<b>🔍 Сервис:</b> {html.escape(service_name)}\n"
            report += f"<b>📅 Период:</b> {start_date.strftime('%d.%m.%Y')} - {end_date.strftime('%d.%m.%Y')}\n\n"
            report += "❌ <b>Аварий не зафиксировано</b>"
        else:
            closed_count = len([f for f in filtered_failures if f["status"] == "closed"])
            open_count = len([f for f in filtered_failures if f["status"] != "closed"])
            
            # Находим точное название сервиса
            exact_service_name = filtered_failures[0].get("service_name", service_name)
            
            report = f"<b>📊 Отчет по сервису за {period_text}</b>\n\n"
            report += f"<b>🔧 Сервис:</b> {html.escape(exact_service_name)}\n"
            report += f"<b>📅 Период:</b> {start_date.strftime('%d.%m.%Y')} - {end_date.strftime('%d.%m.%Y')}\n"
            report += f"<b>📈 Всего аварий:</b> {len(filtered_failures)}\n"
            report += f"<b>✅ Закрыто:</b> {closed_count}\n"
            report += f"<b>🟡 Открыто:</b> {open_count}\n\n"
            
            report += "<b>📋 Список аварий:</b>\n\n"
            
            for i, failure in enumerate(filtered_failures, 1):
                status = "✅" if failure["status"] == "closed" else "🟡"
                fail_time = parse_failure_date(failure["fail_message_date"])
                
                report += f"{i}. {status} <b>{html.escape(fail_time.strftime('%d.%m.%Y %H:%M'))}</b>\n"
                
                # Описание
                description = extract_field(failure['fail_message_text'], 'Комментарий: ') or ''
                if description:
                    short_desc = (description[:100] + "...") if len(description) > 100 else description
                    report += f"   📝 {html.escape(short_desc)}\n"
                
                # Причина (если есть)
                if failure["status"] == "closed":
                    reason = extract_field(failure.get('done_message_text', ''), 'Причина: ') or ''
                    if reason and reason.lower() != "выясняется":
                        report += f"   🔍 <b>Причина:</b> {html.escape(reason[:50])}\n"
                
                # Продолжительность (если закрыта)
                if failure["status"] == "closed":
                    start_fail_time = extract_field(failure['fail_message_text'], 'Начало: ') or ''
                    restored_time = extract_restored_date(failure.get('done_message_text', ''), 
                                                         failure.get('done_message_date', ''))
                    if start_fail_time and restored_time:
                        duration = calculate_duration(start_fail_time, restored_time)
                        report += f"   ⏱️ <b>Длительность:</b> {html.escape(duration)}\n"
                
                report += "\n"
            
            # Добавляем статистику по времени суток
            if len(filtered_failures) > 1:
                # Анализируем время аварий
                hour_distribution = {}
                for failure in filtered_failures:
                    fail_time = parse_failure_date(failure["fail_message_date"])
                    hour = fail_time.hour
                    hour_distribution[hour] = hour_distribution.get(hour, 0) + 1
                
                # Сортируем часы по количеству аварий
                sorted_hours = sorted(hour_distribution.items(), key=lambda x: x[1], reverse=True)
                
                if sorted_hours:
                    report += "<b>📈 Статистика по времени суток:</b>\n\n"
                    for hour, count in sorted_hours[:5]:  # Топ-5 часов
                        report += f"• <b>{hour:02d}:00-{hour:02d}:59</b>: {count} аварий\n"
        
        # Отправляем отчет
        bot.send_message(message.chat.id, report, parse_mode='HTML')
        
        # Предлагаем вернуться
        send_back_option(message.chat.id)
        
    except Exception as e:
        logger.error(f"Ошибка при генерации отчета по сервису: {e}")
        error_msg = html.escape(str(e)[:100])
        bot.send_message(message.chat.id, f"❌ Ошибка при генерации отчета: {error_msg}")
        send_back_option(message.chat.id)
    
@bot.message_handler(func=lambda message: message.text == "Назад")
def handle_back_button(message):
    """Обрабатывает нажатие на кнопку 'Назад'."""
    user_id = message.chat.id
    
    # Полностью очищаем диалог отчетности
    messages_to_delete = dialog_manager.clear_dialog(user_id)
    delete_messages(user_id, messages_to_delete)
    
    # Возвращаем в главное меню
    send_service_button(message.chat.id)
    
    # Добавляем сообщение пользователя и новое меню
    dialog_manager.add_message(user_id, message.message_id)

def send_reminder():
    """Отправляет напоминание в время из конфига с подробным логированием."""
    global frozen_report_message_id
    
    logger.info(f"🔔 Запуск send_reminder() в {config.REMINDER_TIME}")
    
    try:
        now = datetime.now()
        logger.info(f"⏰ Время напоминания: {now.strftime('%H:%M:%S')}")
        
        if frozen_report_message_id:
            chat_link_id = str(NOTIFICATION_CHAT_ID).replace("-100", "")
            message_link = f"https://t.me/c/{chat_link_id}/{frozen_report_message_id}"
            
            # Экранируем специальные символы для MarkdownV2
            safe_message_link = escape_markdown(message_link)
            safe_time = escape_markdown(now.strftime('%H:%M:%S'))
            safe_new_report_time = escape_markdown(config.NEW_REPORT_TIME)
            
            reminder_message = (
                f"🔔 *НАПОМИНАНИЕ*\n\n"
                f"❗ Не забудь отправить отчет руководству\n"
                f"📎 Ссылка на отчет\\: {safe_message_link}\n"
                f"⏰ Время\\: {safe_time}\n"
                f"🕓 Новый отчет будет создан в {safe_new_report_time}"
            )
            
            sent_msg = bot.send_message(NOTIFICATION_CHAT_ID, reminder_message, parse_mode='MarkdownV2')
            logger.info(f"✅ Напоминание отправлено. ID: {sent_msg.message_id}")
            logger.info(f"   Ссылка на замороженный отчет: {message_link}")
            
        else:
            logger.warning("⚠️ Нет замороженного отчета для отправки напоминания")
            
            # Экранируем специальные символы для MarkdownV2
            safe_time = escape_markdown(now.strftime('%H:%M:%S'))
            safe_new_report_time = escape_markdown(config.NEW_REPORT_TIME)
            
            # Отправляем общее напоминание
            reminder_message = (
                f"🔔 *НАПОМИНАНИЕ*\n\n"
                f"❗ Не забудь отправить отчет руководству\n"
                f"⚠️ Замороженный отчет не найден\n"
                f"⏰ Время\\: {safe_time}\n"
                f"🕓 Новый отчет будет создан в {safe_new_report_time}"
            )
            
            sent_msg = bot.send_message(NOTIFICATION_CHAT_ID, reminder_message, parse_mode='MarkdownV2')
            logger.info(f"Отправлено общее напоминание. ID: {sent_msg.message_id}")
            
    except telebot.apihelper.ApiTelegramException as e:
        error_msg = str(e)
        logger.error(f"❌ Ошибка Telegram API при отправке напоминания: {error_msg}")
        
        # Пытаемся отправить без Markdown
        try:
            simple_reminder = (
                f"НАПОМИНАНИЕ\n\n"
                f"Не забудь отправить отчет руководству\n"
                f"Ссылка на отчет: {message_link if 'message_link' in locals() else 'не найдена'}\n"
                f"Время: {now.strftime('%H:%M:%S')}\n"
                f"Новый отчет будет создан в {config.NEW_REPORT_TIME}"
            )
            
            sent_msg = bot.send_message(NOTIFICATION_CHAT_ID, simple_reminder)
            logger.info(f"✅ Напоминание отправлено без Markdown. ID: {sent_msg.message_id}")
            
        except Exception as fallback_error:
            logger.error(f"❌ Не удалось отправить даже простое напоминание: {fallback_error}")
            
    except Exception as e:
        logger.error(f"❌ Общая ошибка при отправке напоминания: {e}")

def freeze_report():
    """Замораживает текущий отчет в время из конфига с подробным логированием."""
    global current_report_message_id, frozen_report_message_id, report_frozen
    
    logger.info(f"❄️ Запуск freeze_report() в {config.REPORT_FREEZE_TIME}")
    
    try:
        now = datetime.now()
        logger.info(f"⏰ Текущее время: {now.strftime('%d.%m.%Y %H:%M:%S')}")
        
        if current_report_message_id:
            logger.info(f"📌 Текущий отчет ID: {current_report_message_id}")
            
            # Замораживаем текущий отчет
            frozen_report_message_id = current_report_message_id
            report_frozen = True
            
            logger.info(f"❄️ Отчет заморожен. Frozen ID: {frozen_report_message_id}")
            
            # Экранируем время для MarkdownV2
            safe_time = escape_markdown(now.strftime('%H:%M:%S'))
            safe_new_report_time = escape_markdown(config.NEW_REPORT_TIME)
            
            # Создаем временное сообщение о предстоящем новом отчете
            temp_message_text = (
                f"🔄 *Новый отчет будет создан в {safe_new_report_time}*\n"
                f"📅 Текущий период завершен\n"
                f"⏰ Время заморозки\\: {safe_time}"
            )
            
            sent_message = bot.send_message(NOTIFICATION_CHAT_ID, temp_message_text, parse_mode='MarkdownV2')
            current_report_message_id = sent_message.message_id
            
            logger.info(f"📝 Временное сообщение создано. ID: {current_report_message_id}")
            
            # Сохраняем данные
            save_report_message_ids()
            
            # Логируем успех
            logger.info("=" * 50)
            logger.info(f"✅ ОТЧЕТ УСПЕШНО ЗАМОРОЖЕН!")
            logger.info(f"   Время: {now.strftime('%H:%M:%S')}")
            logger.info(f"   Замороженный ID: {frozen_report_message_id}")
            logger.info(f"   Новый временный ID: {current_report_message_id}")
            logger.info("=" * 50)
            
        else:
            logger.warning("⚠️ Нет текущего отчета для заморозки. Создаем новый...")
            
            # Если отчета нет, создаем информационное сообщение
            report_frozen = True
            
            # Экранируем время для MarkdownV2
            safe_new_report_time = escape_markdown(config.NEW_REPORT_TIME)
            
            temp_message_text = f"❄️ *Отчет заморожен*\nНовый отчет будет создан в {safe_new_report_time}"
            
            sent_message = bot.send_message(NOTIFICATION_CHAT_ID, temp_message_text, parse_mode='MarkdownV2')
            current_report_message_id = sent_message.message_id
            
            save_report_message_ids()
            logger.info(f"Создано временное сообщение ID: {current_report_message_id}")
            
    except telebot.apihelper.ApiTelegramException as e:
        error_msg = str(e)
        logger.error(f"❌ Ошибка Telegram API при заморозке отчета: {error_msg}")
        
        # Пытаемся отправить без Markdown
        try:
            simple_message = (
                f"Отчет заморожен\n"
                f"Новый отчет будет создан в {config.NEW_REPORT_TIME}\n"
                f"Время: {now.strftime('%H:%M:%S')}"
            )
            
            sent_message = bot.send_message(NOTIFICATION_CHAT_ID, simple_message)
            current_report_message_id = sent_message.message_id
            save_report_message_ids()
            logger.info(f"✅ Сообщение отправлено без Markdown. ID: {current_report_message_id}")
            
        except Exception as fallback_error:
            logger.error(f"❌ Не удалось отправить даже простое сообщение: {fallback_error}")
            
    except Exception as e:
        logger.error(f"❌ Общая ошибка при заморозке отчета: {e}")

def create_new_report():
    """Создает новый отчет в время из конфига с подробным логированием."""
    global current_report_message_id, report_frozen
    
    logger.info(f"🚀 Запуск create_new_report() в {config.NEW_REPORT_TIME}")
    
    try:
        # 1. Логируем текущее состояние
        now = datetime.now()
        logger.info(f"⏰ Текущее время системы: {now.strftime('%d.%m.%Y %H:%M:%S')}")
        
        # 2. Определяем временные границы для нового отчета
        # Новый отчет покрывает период с 8:00 сегодня до 8:00 завтра
        start_time = now.replace(hour=8, minute=0, second=0, microsecond=0)
        end_time = start_time + timedelta(days=1)
        
        logger.info(f"📅 Новый отчетный период: {start_time.strftime('%d.%m.%Y %H:%M')} - {end_time.strftime('%d.%m.%Y %H:%M')}")
        
        # 3. Определяем период предыдущего отчета (который был заморожен)
        previous_start_time = start_time - timedelta(days=1)
        previous_end_time = start_time  # 8:00 сегодня
        
        logger.info(f"📅 Предыдущий отчетный период: {previous_start_time.strftime('%d.%m.%Y %H:%M')} - {previous_end_time.strftime('%d.%m.%Y %H:%M')}")
        
        # 4. Размораживаем отчеты
        report_frozen = False
        logger.info("❄️→🟢 Отчеты разморожены (report_frozen = False)")
        
        # 5. Проверяем незакрытые аварии из предыдущего периода
        logger.info("🔍 Проверка незакрытых аварий из предыдущего периода...")
        
        unclosed_failures = []
        try:
            with open("failures.json", "r", encoding="utf-8") as file:
                failures_data = json.load(file)
            
            logger.info(f"📊 Всего аварий в failures.json: {len(failures_data)}")
            
            for failure in failures_data:
                if failure.get("status") != "closed":
                    try:
                        fail_time = parse_failure_date(failure["fail_message_date"])
                        # Проверяем, началась ли авария в предыдущем периоде
                        if previous_start_time <= fail_time < previous_end_time:
                            unclosed_failures.append({
                                "id": failure.get("failure_id", "N/A"),
                                "service": failure.get("service_name", "N/A"),
                                "start_time": failure.get("fail_message_date", "N/A"),
                                "status": failure.get("status", "N/A"),
                                "original_time": fail_time.strftime('%d.%m.%Y %H:%M'),
                                "failure_obj": failure  # Сохраняем объект аварии
                            })
                            logger.info(f"   ⚠️ Найдена незакрытая авария: {failure['service_name']} (начало: {fail_time.strftime('%d.%m.%Y %H:%M')})")
                    except Exception as e:
                        logger.warning(f"   ❗ Ошибка при анализе аварии {failure.get('failure_id', 'N/A')}: {e}")
            
            if unclosed_failures:
                logger.info(f"📌 Найдено {len(unclosed_failures)} незакрытых аварий из предыдущего периода")
            else:
                logger.info("✅ Нет незакрытых аварий из предыдущего периода")
                
        except Exception as e:
            logger.error(f"❌ Ошибка при чтении failures.json: {e}")
        
        # 6. Генерируем новый отчет С включением незакрытых аварий
        logger.info("🔄 Генерация нового отчета с включением незакрытых аварий...")
        
        # Включаем параметр include_unclosed_from_previous=True
        report = generate_report(start_time, end_time, include_unclosed_from_previous=True)
        
        # 7. Проверяем длину отчета
        report_length = len(report)
        logger.info(f"📏 Длина отчета: {report_length} символов")
        
        if report_length > 4096:
            logger.warning(f"⚠️ Отчет превышает лимит Telegram на {report_length - 4096} символов")
            if report_length > 4096:
                report = report[:4000] + "\n\n\\.\\.\\. \\(отчет обрезан из\\-за ограничений Telegram\\) \\.\\.\\."
                logger.warning("Отчет был обрезан до 4000 символов")
        
        # 8. Отправляем новый отчет в чат
        logger.info("📤 Отправка отчета в Telegram...")
        try:
            sent_message = bot.send_message(NOTIFICATION_CHAT_ID, report, parse_mode='MarkdownV2')
            current_report_message_id = sent_message.message_id
            logger.info(f"✅ Отчет отправлен. ID сообщения: {current_report_message_id}")
        except telebot.apihelper.ApiTelegramException as e:
            logger.error(f"❌ Ошибка Telegram при отправке отчета: {e}")
            raise
        
        # 9. Сохраняем данные о новом отчете
        save_report_message_ids()
        logger.info("💾 Данные отчета сохранены в report_message_id.json")
        
        # 10. Создаем информационное сообщение о новом отчете
        logger.info("📝 Создание информационного сообщения...")
        
        # Экранируем данные для MarkdownV2
        safe_time = escape_markdown(now.strftime('%H:%M:%S'))
        safe_start_time = escape_markdown(start_time.strftime('%d.%m.%Y %H:%M'))
        safe_end_time = escape_markdown(end_time.strftime('%d.%m.%Y %H:%M'))
        
        # Добавляем информацию о перенесенных авариях
        unclosed_info = ""
        if unclosed_failures:
            unclosed_info = f"\n📌 *Незакрытых аварий перенесено\\:* {len(unclosed_failures)}"
            for i, failure in enumerate(unclosed_failures[:3], 1):
                safe_service = escape_markdown(failure['service'])
                unclosed_info += f"\n{i}\\. {safe_service}"
            if len(unclosed_failures) > 3:
                unclosed_info += f"\n\\.\\.\\. и еще {len(unclosed_failures) - 3}"
        
        info_message = (
            f"📊 *Новый отчет создан*\n"
            f"⏰ Время\\: {safe_time}\n"
            f"📅 Период\\: {safe_start_time} \\- {safe_end_time}\n"
            f"🔗 ID сообщения\\: {current_report_message_id}"
            f"{unclosed_info}"
        )
        
        try:
            bot.send_message(NOTIFICATION_CHAT_ID, info_message, parse_mode='MarkdownV2')
            logger.info("✅ Информационное сообщение отправлено")
        except Exception as e:
            logger.warning(f"⚠️ Не удалось отправить информационное сообщение: {e}")
        
        # 11. Финальное логирование успеха
        logger.info("=" * 60)
        logger.info(f"🎉 НОВЫЙ ОТЧЕТ УСПЕШНО СОЗДАН!")
        logger.info(f"   Время создания: {now.strftime('%d.%m.%Y %H:%M:%S')}")
        logger.info(f"   ID сообщения: {current_report_message_id}")
        logger.info(f"   Период отчета: {start_time.strftime('%d.%m.%Y %H:%M')} - {end_time.strftime('%d.%m.%Y %H:%M')}")
        logger.info(f"   Незакрытых аварий перенесено: {len(unclosed_failures)}")
        logger.info("=" * 60)
        
    except telebot.apihelper.ApiTelegramException as e:
        logger.error(f"❌ Ошибка Telegram API: {e}")
        
        # Пытаемся отправить сообщение об ошибке
        try:
            error_message = f"⚠️ *Ошибка при создании нового отчета*\n\n{str(e)[:200]}..."
            bot.send_message(NOTIFICATION_CHAT_ID, error_message, parse_mode='MarkdownV2')
        except:
            logger.error("Не удалось отправить сообщение об ошибке")
        
    except Exception as e:
        logger.error(f"❌ Критическая ошибка при создании отчета: {e}", exc_info=True)
        
        # Пытаемся создать минимальный отчет в случае ошибки
        try:
            logger.info("🔄 Попытка создать резервный отчет...")
            
            now = datetime.now()
            start_time = now.replace(hour=8, minute=0, second=0, microsecond=0)
            end_time = start_time + timedelta(days=1)
            
            fallback_report = (
                f"*НОВЫЙ ОТЧЕТ*\n"
                f"*Период\\:* {escape_markdown(start_time.strftime('%d\\.%m\\.%Y %H\\:%M'))} \\- {escape_markdown(end_time.strftime('%d\\.%m\\.%Y %H\\:%M'))}\n\n"
                f"⚠️ *ВНИМАНИЕ\\:* Не удалось сформировать полный отчет\n"
                f"🕒 Время создания\\: {escape_markdown(now.strftime('%H\\:%M\\:%S'))}\n"
                f"📋 Проверьте файл failures\\.json и логи бота\n\n"
                f"_Отчет будет обновлен автоматически через 5 минут_"
            )
            
            sent_message = bot.send_message(NOTIFICATION_CHAT_ID, fallback_report, parse_mode='MarkdownV2')
            current_report_message_id = sent_message.message_id
            
            # Сохраняем данные о резервном отчете
            save_report_message_ids()
            
            logger.info("✅ Резервный отчет создан")
            
        except Exception as fallback_error:
            logger.error(f"❌ Не удалось создать даже резервный отчет: {fallback_error}")

def extract_original_fail_time(failure):
    """Извлекает оригинальное время начала аварии из текста."""
    import re
    
    text = failure.get("fail_message_text", "")
    lines = text.split("\n")
    
    for line in lines:
        if "Начало:" in line and "(перенесено" in line:
            # Извлекаем дату из строки типа "Начало: 15.12.2025 07:30 (перенесено...)"
            match = re.search(r'Начало:\s*([\d\.]+\s+[\d:]+)', line)
            if match:
                try:
                    return parse_failure_date(match.group(1))
                except:
                    pass
    
    # Если не нашли, используем обычное время
    return parse_failure_date(failure.get("fail_message_date", ""))

def transfer_unclosed_failures_to_new_report():
    """Переносит незакрытые аварии из предыдущего периода в новый."""
    
    logger.info("Перенос незакрытых аварий в новый отчет...")
    
    now = datetime.now()
    cutoff_time = now.replace(hour=8, minute=0, second=0, microsecond=0)
    
    with open("failures.json", "r", encoding="utf-8") as file:
        failures_data = json.load(file)
    
    transferred_count = 0
    
    for failure in failures_data:
        if failure["status"] != "closed":
            fail_time = parse_failure_date(failure["fail_message_date"])
            
            # Если авария началась до 8:00 и еще не закрыта
            if fail_time < cutoff_time:
                logger.info(f"Перенос аварии {failure['failure_id']} ({failure['service_name']})")
                
                # Обновляем время регистрации на 8:00 нового периода
                # Это нужно, чтобы авария попала в новый отчет
                failure["fail_message_date"] = cutoff_time.strftime('%d.%m.%Y %H:%M')
                
                # Также обновляем время в тексте сообщения FAIL
                if "fail_message_text" in failure:
                    # Ищем строку с временем начала
                    lines = failure["fail_message_text"].split("\n")
                    for i, line in enumerate(lines):
                        if line.startswith("Начало:"):
                            # Сохраняем оригинальное время начала в комментарии
                            original_time = line.split("Начало:")[1].strip()
                            # Обновляем время регистрации в отчете
                            lines[i] = f"Начало: {original_time} (перенесено в новый отчет {cutoff_time.strftime('%d.%m.%Y %H:%M')})"
                            break
                    failure["fail_message_text"] = "\n".join(lines)
                
                transferred_count += 1
    
    if transferred_count > 0:
        with open("failures.json", "w", encoding="utf-8") as file:
            json.dump(failures_data, file, ensure_ascii=False, indent=4)
        
        logger.info(f"Перенесено {transferred_count} незакрытых аварий в новый отчет.")
    
    return transferred_count

def setup_scheduler():
    """Настраивает задачи по расписанию."""
    # Используем время из конфига
    schedule.every().day.at(config.REPORT_FREEZE_TIME).do(freeze_report)
    schedule.every().day.at(config.REMINDER_TIME).do(send_reminder)
    schedule.every().day.at(config.NEW_REPORT_TIME).do(create_new_report)

    def run_scheduler():
        while True:
            schedule.run_pending()
            threading.Event().wait(1)

    threading.Thread(target=run_scheduler, daemon=True).start()

def run_bot_with_retry():
    """Запускает бота с повторными попытками при ошибках."""
    max_retries = 5
    retry_delay = 30  # секунды
    
    for attempt in range(max_retries):
        try:
            logger.info(f"Запуск бота, попытка {attempt + 1}/{max_retries}")
            run_bot()
        except Exception as e:
            logger.error(f"Ошибка при работе бота: {e}")
            if attempt < max_retries - 1:
                logger.info(f"Повторная попытка через {retry_delay} секунд...")
                time.sleep(retry_delay)
            else:
                logger.error("Достигнуто максимальное количество попыток. Бот остановлен.")
                raise

def run_bot():
    """Запускает бота."""
    global current_report_message_id  # Добавьте эту строку
    
    # Загружаем сохраненные данные
    load_report_message_ids()
    
    # Создаем начальный отчет, если его нет
    if not current_report_message_id:
        report = generate_report()
        sent_message = bot.send_message(NOTIFICATION_CHAT_ID, report, parse_mode='MarkdownV2')
        current_report_message_id = sent_message.message_id
        save_report_message_ids()
    
    # Отправляем кнопку в чат при запуске бота
    send_service_button(NOTIFICATION_CHAT_ID)
    
    # Запускаем фоновую задачу для проверки аварий
    threading.Thread(target=background_check_failures, args=(NOTIFICATION_CHAT_ID,), daemon=True).start()
    
    # Запускаем планировщик для задач с фиксированным временем
    setup_scheduler()
    
    # Запускаем бота
    bot.infinity_polling()   
    
if __name__ == "__main__":
    run_bot_with_retry()
    run_bot()