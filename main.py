from telethon import TelegramClient, events
from datetime import datetime
import json
import logging
import pytz
from telegram import Bot
from telegram.error import TelegramError
from bot_handler import run_bot, load_excel_data, EXCEL_FILE_PATH
from utils import extract_field, escape_markdown
from config import (
    API_ID, API_HASH, PHONE_NUMBER, GROUP_USERNAME, FAILURES_FILE, BOT_TOKEN,
    NOTIFICATION_CHAT_ID, KEYWORDS, MASS_FAILURE_NOTIFICATION
)
import threading
from fuzzywuzzy import fuzz
import re
from config import EXCLUDE_WORDS

# Настройка логгинга
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Ваш часовой пояс
TIMEZONE = pytz.timezone('Europe/Moscow')

# Функции работы с JSON файлами
def load_data(filename):
    logger.info(f"Загрузка данных из файла: {filename}")
    try:
        with open(filename, 'r', encoding='utf-8') as f:
            content = f.read()
            if not content:
                logger.warning(f"Файл {filename} пуст.")
                return []
            data = json.loads(content)
            logger.info(f"Данные успешно загружены из {filename}.")
            return data
    except FileNotFoundError:
        logger.error(f"Файл {filename} не найден.")
        return []
    except json.JSONDecodeError:
        logger.error(f"Ошибка декодирования JSON в файле {filename}.")
        return []

def save_data(filename, data):
    logger.info(f"Сохранение данных в файл: {filename}")
    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
        logger.info(f"Данные успешно сохранены в {filename}.")

# Инициализация клиентов
client = TelegramClient('session_name', API_ID, API_HASH)
bot = Bot(token=BOT_TOKEN)

# Загружаем Excel
logger.info("Загрузка данных из Excel.")
services_to_chats = load_excel_data(EXCEL_FILE_PATH)
logger.info(f"Данные из Excel загружены")

def clean_service_name(service_name, exclude_words):
    """
    Убирает слова исключения из названия сервиса.
    """
    for word in exclude_words:
        service_name = service_name.replace(word, "").strip()
    return service_name

# Функция для проверки сервиса в таблице
def check_service_in_table(service_name):
    logger.info(f"Проверка сервиса в таблице: {service_name}")
    found_chats = {}
    for services_combined, chats in services_to_chats.items():
        service_variants = [s.strip().lower() for s in services_combined.split(',')]
        for variant in service_variants:
            if fuzz.partial_ratio(variant, service_name.lower()) > 80:
                found_chats[services_combined] = chats
                break
    if found_chats:
        logger.info(f"Найдены чаты для сервиса {service_name}: {found_chats}")
    else:
        logger.info(f"Сервис {service_name} отсутствует в таблице.")
    return found_chats or None

# Вспомогательные функции
def extract_failure_id(message_text):
    logger.info(f"Извлечение ID сбоя из сообщения: {message_text}")
    for line in message_text.split("\n"):
        if "Массовый сбой:" in line:
            failure_id = line.split("Массовый сбой:")[1].strip()
            logger.info(f"Извлеченный ID сбоя: {failure_id}")
            return failure_id
    logger.info("ID сбоя не найден.")
    return None


        
async def send_notification_bot(text):
    logger.info("Попытка отправки уведомления через бота.")
    try:
        logger.info(f"Текст уведомления: {text}")
        await bot.send_message(chat_id=NOTIFICATION_CHAT_ID, text=text, parse_mode='MarkdownV2')
        logger.info("Уведомление успешно отправлено.")
    except TelegramError as e:
        logger.error(f"Ошибка при отправке уведомления: {e}")

# Основная функция для подготовки сообщений с использованием MarkdownV2
async def prepare_notification(message_text, failure_id, message_date_local, keyword):
    logger.info(f"Подготовка уведомления для сообщения: {message_text}")
    message_text = escape_markdown(message_text)
    logger.info(f"Сообщение после экранирования: {message_text}")
    
    # Извлекаем сервис в зависимости от ключевого слова
    if keyword == "FAIL&DONE:":
        service = message_text.split("FAIL&DONE:")[1].split("\n")[0].strip()
        service = clean_service_name(service, EXCLUDE_WORDS)  # Очищаем название сервиса
    else:
        service = (
            extract_field(message_text, "FAIL: ") or
            extract_field(message_text, "UPDATE: ") or
            extract_field(message_text, "DONE: ") or ""
        )
        service = clean_service_name(service, EXCLUDE_WORDS)  # Очищаем название сервиса
    logger.info(f"Извлеченный сервис: {service}")

    # Остальные поля
    start_time = extract_field(message_text, "Начало: ") or ""
    comment = extract_field(message_text, "Комментарий: ") or ""
    ib_suspicion = extract_field(message_text, "Подозрение на инцидент ИБ: ") or ""
    restored_time = extract_field(message_text, "Восстановлено: ") or ""
    reason = extract_field(message_text, "Причина: ") or ""
    failure_id_escaped = escape_markdown(failure_id)

    # Формируем сообщение
    failure_text = ""
    if keyword == "FAIL&DONE:":
        failure_text = (
            "✅ *Авария Закрыта:* ✅\n\n"
            f"*Сервис:* {service}\n"
            f"*Начало:* {start_time}\n"
            f"*Восстановлено:* {restored_time}\n"
            f"*Комментарий:* {comment}\n"
            f"*Причина:* {reason}\n"
            f"*Подозрение на инцидент ИБ:* {ib_suspicion}\n"
            f"*Массовый сбой:* {failure_id_escaped}"
        )
    elif keyword == "FAIL:":
        failure_text = (
            "‼️ *Новая Авария:* ‼️\n\n"
            f"*Сервис:* {service}\n"
            f"*Начало:* {start_time}\n"
            f"*Время регистрации:* {escape_markdown(message_date_local.strftime('%d.%m.%Y %H:%M'))}\n"
            f"*Комментарий:* {comment}\n"
            f"*Подозрение на инцидент ИБ:* {ib_suspicion}\n"
            f"*Массовый сбой:* {failure_id_escaped}"
        )
    elif keyword == "DONE:":
        failure_text = (
            "✅ *Авария Закрыта:* ✅\n\n"
            f"*Сервис:* {service}\n"
            f"*Начало:* {start_time}\n"
            f"*Восстановлено:* {restored_time}\n"
            f"*Комментарий:* {comment}\n"
            f"*Причина:* {reason}\n"
            f"*Подозрение на инцидент ИБ:* {ib_suspicion}\n"
            f"*Массовый сбой:* {failure_id_escaped}"
        )
    elif keyword == "UPDATE:":
        failure_text = (
            "🔄 *Обновление аварии:* 🔄\n\n"
            f"*Сервис:* {service}\n"
            f"*Начало:* {start_time}\n"
            f"*Время регистрации:* {escape_markdown(message_date_local.strftime('%d.%m.%Y %H:%M'))}\n"
            f"*Комментарий:* {comment}\n"
            f"*Подозрение на инцидент ИБ:* {ib_suspicion}\n"
            f"*Массовый сбой:* {failure_id_escaped}"
        )
    else:
        failure_text = (
            "ℹ️ *Информация:* ℹ️\n\n"
            f"*Сервис:* {service}\n"
            f"*Начало:* {start_time}\n"
            f"*Время регистрации:* {escape_markdown(message_date_local.strftime('%d.%m.%Y %H:%M'))}\n"
            f"*Комментарий:* {comment}\n"
            f"*Подозрение на инцидент ИБ:* {ib_suspicion}\n"
            f"*Массовый сбой:* {failure_id_escaped}"
        )

    # Добавляем инфо о чатах
    if service:
        chats_grouped = check_service_in_table(service)
        if chats_grouped:
            failure_text += escape_markdown("\n\nДля сервиса предусмотрено оповещение в чаты:\n\n")
            for services_combined, chats in chats_grouped.items():
                failure_text += f"Для сервиса *{escape_markdown(services_combined)}*:\n"
                failure_text += "\n".join(f"✅ {escape_markdown(chat)}" for chat in chats) + "\n\n"
        else:
            failure_text += escape_markdown("\n\nСервис отсутствует в таблице.")
    else:
        failure_text += escape_markdown("\n\nНазвание сервиса не найдено в сообщении.")

    logger.info(f"Сформированный текст уведомления:\n{failure_text}")
    return failure_text

# Обработчик новых сообщений
@client.on(events.NewMessage(chats=GROUP_USERNAME))
async def handler(event):
    message_text = event.message.message
    message_date_utc = event.message.date
    message_date_local = message_date_utc.astimezone(TIMEZONE)

    logger.info(f"Новое сообщение: {message_text}")

    failure_id = extract_failure_id(message_text)
    if failure_id:
        failures = load_data(FAILURES_FILE)
        existing_failure = next((f for f in failures if f["failure_id"] == failure_id), None)

        logger.info(f"Извлеченный ID сбоя: {failure_id}")
        logger.info(f"Найденный существующий сбой: {existing_failure}")

        # Извлечение названия сервиса
        service = extract_field(message_text, "FAIL: ") or extract_field(message_text, "UPDATE: ") or extract_field(message_text, "DONE: ") or ""
        service = clean_service_name(service, EXCLUDE_WORDS)  # Очищаем название сервиса

        # Обработка начала массового сбоя
        if message_text.startswith(MASS_FAILURE_NOTIFICATION):
            if not existing_failure:
                failures.append({
                    "failure_id": failure_id,
                    "service_name": service,
                    "fail_message_text": message_text.split("\n", 1)[1],
                    "fail_message_date": message_date_local.strftime('%Y-%m-%d %H:%M:%S'),
                    "status": "open",
                    "updates": []
                })
                save_data(FAILURES_FILE, failures)

                notification_text = await prepare_notification(message_text, failure_id, message_date_local, "FAIL:")
                if notification_text:
                    await send_notification_bot(notification_text)

        # Обработка ключевых слов
        for keyword in KEYWORDS:
            if message_text.startswith(keyword):
                if not existing_failure:
                    failure_data = {
                        "failure_id": failure_id,
                        "service_name": service,
                        "fail_message_text": message_text,
                        "fail_message_date": message_date_local.strftime('%Y-%m-%d %H:%M:%S'),
                        "status": "closed" if keyword in ("DONE:", "FAIL&DONE:") else "open" if keyword == "FAIL:" else "update",
                        "updates": []
                    }
                    if keyword in ("DONE:", "FAIL&DONE:"):
                        failure_data["done_message_text"] = message_text
                        failure_data["done_message_date"] = message_date_local.strftime('%Y-%m-%d %H:%M:%S')
                    failures.append(failure_data)
                    save_data(FAILURES_FILE, failures)

                    notification_text = await prepare_notification(message_text, failure_id, message_date_local, keyword)
                    if notification_text:
                        await send_notification_bot(notification_text)

                elif existing_failure and keyword == "UPDATE:":
                    # Обновление
                    existing_failure["updates"].append({
                        "updates_message_text": message_text,
                        "updates_message_date": message_date_local.strftime('%Y-%m-%d %H:%M:%S')
                    })
                    save_data(FAILURES_FILE, failures)
                    # Отправка обновления
                    notification_text = await prepare_notification(message_text, failure_id, message_date_local, keyword)
                    if notification_text:
                        await send_notification_bot(notification_text)

                elif existing_failure and (keyword == "DONE:" or keyword == "FAIL&DONE:"):
                    existing_failure["status"] = "closed"
                    existing_failure["done_message_text"] = message_text
                    existing_failure["done_message_date"] = message_date_local.strftime('%Y-%m-%d %H:%M:%S')
                    logger.info(f"Данные перед сохранением: {existing_failure}")
                    save_data(FAILURES_FILE, failures)
                    logger.info(f"Авария закрыта: {failure_id}")

                    # Отправка уведомления в Телеграм
                    notification_text = await prepare_notification(message_text, failure_id, message_date_local, keyword)
                    if notification_text:
                        await send_notification_bot(notification_text)

# И главный запуск
def main():
    logger.info("Запуск бота в отдельном потоке.")
    threading.Thread(target=run_bot).start()
    logger.info("Запуск Telegram клиента.")
    client.start(phone=PHONE_NUMBER)
    client.run_until_disconnected()

if __name__ == '__main__':
    logger.info("Скрипт запущен.")
    main()