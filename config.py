# Telegram API credentials
API_ID = 21153799
API_HASH = ''
PHONE_NUMBER = '+79588438055'
GROUP_USERNAME = -1001488723244  #Откуда собираем данные по авариям -5002781105 (Типа IT emergency), -1001488723244 (боевой)

# Бот для уведомлений
BOT_TOKEN = ''
NOTIFICATION_CHAT_ID = -1003312162074 #Куда шлём отчеты по авариям (Типа Взаимодействие ДС)

# Файлы для хранения данных
FAILURES_FILE = 'failures.json'
EXCEL_FILE_PATH = 'static/files/data.xlsx'  # Путь к Excel файлу

# Ключевые слова для сбора сообщений
KEYWORDS = ["FAIL:", "DONE:", "FAIL&DONE:", "UPDATE:"]

# Уведомление о начале массового сбоя
MASS_FAILURE_NOTIFICATION = "уведомление о начале массового сбоя"

# Слова исключения для названия сервисов
EXCLUDE_WORDS = [
    "Деградация", "Частичная Деградация", "Полная недоступность", "БД", "Влияние"
]

# Настройки времени для задач
REPORT_FREEZE_TIME = "08:00"  # Время заморозки отчета "08:00"
REMINDER_TIME = "08:20"  # Время для отправки напоминания "08:20"
NEW_REPORT_TIME = "08:30"  # Время для создания нового отчета "08:30"
CHECK_FAILURES_INTERVAL = 300  # Интервал проверки аварий в секундах для отчёта(5 минут - 300 секунд)

# Настройки экспорта участников
EXPORT_MAX_PARTICIPANTS = 10000  # Максимальное количество участников для экспорта
EXPORT_TIMEOUT = 300  # Таймаут экспорта в секундах
EXPORT_CACHE_TTL = 3600  # Время жизни кэша списка чатов

# Форматы экспорта
SUPPORTED_EXPORT_FORMATS = ['csv', 'excel']
DEFAULT_EXPORT_FORMAT = 'csv'