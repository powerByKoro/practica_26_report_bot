import re
from datetime import datetime
import logging

# Настройка логгинга
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def extract_datetime(text, prefix):
    """Извлекает дату и время из строки с префиксом, с запятой или без."""
    lines = text.split("\n")
    pattern = rf'{re.escape(prefix)}\s*([\d\.]+),?\s*([\d\:]+)'
    for line in lines:
        if line.startswith(prefix):
            match = re.search(pattern, line)
            if match:
                date_part = match.group(1).strip()
                time_part = match.group(2).strip()
                # Попытка парсинга
                try:
                    return datetime.strptime(f"{date_part} {time_part}", "%d.%m.%Y %H:%M")
                except ValueError:
                    pass
    return None

def calculate_duration(start_time, end_time):
    """Рассчитывает длительность между двумя временами в формате "Часы Минуты"."""
    if not start_time or not end_time:
        return None
    duration = end_time - start_time
    total_seconds = duration.total_seconds()
    hours = int(total_seconds // 3600)
    minutes = int((total_seconds % 3600) // 60)
    return f"{hours}ч {minutes}м"
    
# Функция экранирования MarkdownV2
def escape_markdown(text):
    """
    Экранирует символы для MarkdownV2.
    Все специальные символы: _ * [ ] ( ) ~ ` > # + - = | { } . !
    """
    if not text:
        return ""
    
    # Все специальные символы для MarkdownV2
    escape_chars = r'_*[]()~`>#+-=|{}.!'
    
    result = []
    for char in str(text):
        if char in escape_chars:
            result.append('\\' + char)
        else:
            result.append(char)
    
    return ''.join(result)
   
def extract_field(message_text, field):
    """Извлекает значение поля из текста сообщения."""    
    if not message_text:
        logger.warning("Сообщение пустое.")
        return None
    
    # Удаляем пробелы по краям и разбиваем текст на строки
    lines = message_text.strip().split("\n")
    for line in lines:
        if field in line:
            # Извлекаем значение после поля
            value = line.split(field)[1].strip()
            # Удаляем "(MSK)", если оно есть
            if "(MSK)" in value:
                value = value.replace("(MSK)", "").strip()            
            return value
    
    #logger.warning(f"Поле '{field}' не найдено в сообщении.")
    return None