from flask import Flask, render_template, request, redirect, send_file, flash
from utils import extract_datetime, calculate_duration
from datetime import datetime, timedelta
import json
import os
from config import FAILURES_FILE
from flask_paginate import Pagination, get_page_parameter
import shutil
from flask_paginate import Pagination, get_page_parameter

app = Flask(__name__)
app.secret_key = os.urandom(24)  # Генерация случайного секретного ключа
# Добавляем функции в контекст шаблонов
app.jinja_env.globals.update(
    extract_datetime=extract_datetime,
    calculate_duration=calculate_duration,
    datetime=datetime
)

def ensure_failures_file_exists(filename):
    """Создает файл, если он не существует."""
    if not os.path.exists(filename):
        with open(filename, 'w', encoding='utf-8') as file:
            json.dump([], file)

def load_data(filename):
    """Загружает данные из JSON-файла."""
    try:
        with open(filename, 'r', encoding='utf-8') as file:
            content = file.read()
            if not content:  # Если файл пустой
                return []
            return json.loads(content)
    except FileNotFoundError:
        return []  # Если файл не существует
    except json.JSONDecodeError:
        return []  # Если файл содержит невалидный JSON

ensure_failures_file_exists(FAILURES_FILE)

def save_data(filename, data):
    """Сохраняет данные в JSON-файл."""
    with open(filename, 'w', encoding='utf-8') as file:
        json.dump(data, file, indent=4, ensure_ascii=False)

@app.route('/')
def dashboard():
    failures = load_data(FAILURES_FILE)
    open_failures = [f for f in failures if f["status"] == "open"]
    open_failures_sorted = sorted(open_failures, key=lambda x: datetime.strptime(x["fail_message_date"], '%Y-%m-%d %H:%M:%S'), reverse=True)

    # Заменяем текст аварии на текст из последнего UPDATE, если он есть
    for failure in open_failures_sorted:
        if failure.get("updates"):
            failure["fail_message_text"] = failure["updates"][-1]["updates_message_text"]
    # Передаем текущее время в шаблон
    now = datetime.now()
    return render_template('dashboard.html', open_failures=open_failures_sorted, count=len(open_failures_sorted), datetime=datetime)
        
@app.route('/closed')
def closed():
    """Отображает закрытые аварии с фильтрами и пагинацией."""
    failures = load_data(FAILURES_FILE)
    filter_param = request.args.get('filter', 'today')
    closed_failures = [f for f in failures if f["status"] == "closed"]

    today = datetime.now().date()
    if filter_param == 'today':
        closed_failures = [f for f in closed_failures if "done_message_date" in f and datetime.strptime(f["done_message_date"], '%Y-%m-%d %H:%M:%S').date() == today]
    elif filter_param == 'yesterday':
        yesterday = today - timedelta(days=1)
        closed_failures = [f for f in closed_failures if "done_message_date" in f and datetime.strptime(f["done_message_date"], '%Y-%m-%d %H:%M:%S').date() == yesterday]
    elif filter_param == 'week':
        week = today - timedelta(days=7)
        closed_failures = [f for f in closed_failures if "done_message_date" in f and datetime.strptime(f["done_message_date"], '%Y-%m-%d %H:%M:%S').date() >= week]
    elif filter_param == 'month':
        month = today - timedelta(days=30)
        closed_failures = [f for f in closed_failures if "done_message_date" in f and datetime.strptime(f["done_message_date"], '%Y-%m-%d %H:%M:%S').date() >= month]
    elif filter_param == 'year':
        year = today - timedelta(days=365)
        closed_failures = [f for f in closed_failures if "done_message_date" in f and datetime.strptime(f["done_message_date"], '%Y-%m-%d %H:%M:%S').date() >= year]

    # Пагинация
    page = request.args.get(get_page_parameter(), type=int, default=1)
    per_page = 20
    total = len(closed_failures)
    pagination = Pagination(page=page, per_page=per_page, total=total, css_framework='bootstrap5')
    closed_failures_sorted = sorted(closed_failures, key=lambda x: datetime.strptime(x.get("done_message_date", x["fail_message_date"]), '%Y-%m-%d %H:%M:%S'), reverse=True)
    closed_failures_paginated = closed_failures_sorted[(page-1)*per_page:page*per_page]

    # Динамический заголовок
    filter_labels = {
        'today': 'Сегодня',
        'yesterday': 'Вчера',
        'week': 'Неделя',
        'month': 'Месяц',
        'year': 'Год',
    }
    filter_label = filter_labels.get(filter_param, 'Сегодня')
    header_text = f"Закрытые аварии ({filter_label} - {len(closed_failures_paginated)})"

    return render_template('closed.html', closed_failures=closed_failures_paginated, filter_param=filter_param, pagination=pagination, header_text=header_text)
    
@app.route('/admin', methods=['GET', 'POST'])
def admin():
    failures = load_data(FAILURES_FILE)

    # Сбросить все аварии
    if request.method == 'POST' and 'reset_all' in request.form:
        save_data(FAILURES_FILE, [])
        return redirect('/admin')

    # Удалить конкретную аварию
    if request.method == 'POST' and 'delete_failure' in request.form:
        failure_id = request.form.get('failure_id')
        failures = [f for f in failures if f['failure_id'] != failure_id]
        save_data(FAILURES_FILE, failures)
        return redirect('/admin')

    # Изменить статус аварии
    if request.method == 'POST' and 'toggle_status' in request.form:
        failure_id = request.form.get('failure_id')
        for f in failures:
            if f['failure_id'] == failure_id:
                if f['status'] == 'open':
                    # Закрываем аварию
                    f['status'] = 'closed'
                    f['done_message_date'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')  # Текущее время
                    f['done_message_text'] = f['fail_message_text'] + '\n**Закрыто вручную**'  # Добавляем текст
                else:
                    # Открываем аварию
                    f['status'] = 'open'
                    f.pop('done_message_date', None)  # Убираем дату закрытия
                    f.pop('done_message_text', None)  # Убираем текст закрытия
        save_data(FAILURES_FILE, failures)
        return redirect('/admin')

    # Поиск аварий
    search_query = request.args.get('search', '').strip()
    if search_query:
        failures = [
            f for f in failures
            if search_query.lower() in f['failure_id'].lower() or search_query.lower() in f['fail_message_text'].lower()
        ]

    # Сортировка: сначала открытые, потом закрытые
    failures_sorted = sorted(failures, key=lambda x: (x['status'] == 'closed', x['fail_message_date']), reverse=False)

    # Пагинация
    page = request.args.get(get_page_parameter(), type=int, default=1)
    per_page = 20
    total = len(failures_sorted)
    pagination = Pagination(page=page, per_page=per_page, total=total, css_framework='bootstrap5')
    failures_paginated = failures_sorted[(page - 1) * per_page:page * per_page]

    return render_template('admin.html', failures=failures_paginated, pagination=pagination)
    
@app.route('/admin/backup', methods=['POST'])
def backup_db():
    try:
        # Создаем копию файла failures.json
        backup_file = 'failures_backup.json'
        shutil.copyfile(FAILURES_FILE, backup_file)
        # Отправляем файл пользователю
        return send_file(backup_file, as_attachment=True)
    except Exception as e:
        flash(f'Ошибка при создании резервной копии: {str(e)}', 'danger')
        return redirect('/admin')

@app.route('/admin/restore', methods=['POST'])
def restore_db():
    try:
        # Получаем файл из запроса
        file = request.files.get('backup_file')
        if file and file.filename.endswith('.json'):
            # Сохраняем файл
            file.save(FAILURES_FILE)
            flash('База данных успешно восстановлена из резервной копии.', 'success')
        else:
            flash('Неверный файл. Пожалуйста, загрузите файл в формате JSON.', 'danger')
        return redirect('/admin')
    except Exception as e:
        flash(f'Ошибка при восстановлении базы данных: {str(e)}', 'danger')
        return redirect('/admin')

if __name__ == '__main__':
    app.run(debug=True)