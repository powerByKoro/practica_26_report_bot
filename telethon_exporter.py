# telethon_exporter.py
import asyncio
import csv
import io
import logging
from datetime import datetime
from telethon import TelegramClient
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.functions.messages import GetDialogsRequest
from telethon.tl.types import InputPeerEmpty
import threading

logger = logging.getLogger(__name__)

class TelethonExporter:
    """Экспортер участников чата с использованием Telethon (полный список)"""
    
    def __init__(self, api_id, api_hash, phone):
        self.api_id = api_id
        self.api_hash = api_hash
        self.phone = phone
        self.client = None
        self.is_connected = False
        self.lock = threading.Lock()
        
    async def _connect(self):
        """Устанавливает соединение с Telegram"""
        if not self.is_connected or self.client is None:
            self.client = TelegramClient(
                f'session_{self.phone}',
                self.api_id,
                self.api_hash,
                system_version='4.16.30-vxCUSTOM'
            )
            await self.client.start(phone=self.phone)
            self.is_connected = True
            logger.info("Telethon клиент подключен")
    
    async def _disconnect(self):
        """Закрывает соединение"""
        if self.client and self.is_connected:
            await self.client.disconnect()
            self.is_connected = False
            logger.info("Telethon клиент отключен")
    
    async def get_chat_list(self):
        """Получает список доступных чатов"""
        await self._connect()
        
        try:
            chats = []
            result = await self.client(GetDialogsRequest(
                offset_date=None,
                offset_id=0,
                offset_peer=InputPeerEmpty(),
                limit=100,
                hash=0
            ))
            chats.extend(result.chats)
            
            # Фильтруем группы и супергруппы
            groups = []
            for chat in chats:
                try:
                    if hasattr(chat, 'megagroup') and chat.megagroup:
                        groups.append(chat)
                    elif hasattr(chat, 'broadcast') and not chat.broadcast:
                        groups.append(chat)
                except:
                    continue
            
            return groups
            
        except Exception as e:
            logger.error(f"Ошибка получения списка чатов: {e}")
            return []
    
    async def export_all_members(self, chat_id, export_format='csv'):
        """Экспортирует всех участников указанного чата"""
        await self._connect()
        
        try:
            # Получаем информацию о чате
            chat = await self.client.get_entity(chat_id)
            chat_title = chat.title if hasattr(chat, 'title') else "Чат"
            
            # Получаем всех участников
            participants = await self.client.get_participants(chat)
            total_participants = len(participants)
            
            logger.info(f"Найдено {total_participants} участников в чате {chat_title}")
            
            # Создаем файл
            if export_format.lower() == 'csv':
                return self._create_csv_file(participants, chat_title, total_participants)
            else:
                return self._create_excel_file(participants, chat_title, total_participants)
                
        except Exception as e:
            logger.error(f"Ошибка экспорта участников: {e}")
            raise
        finally:
            await self._disconnect()
    
    def _create_csv_file(self, participants, chat_title, total_count):
        """Создает CSV файл"""
        output = io.StringIO()
        writer = csv.writer(output, delimiter=';', quotechar='"', quoting=csv.QUOTE_MINIMAL)
        
        # Заголовок
        writer.writerow(['№', 'Имя', 'Фамилия', 'Username', 'ID', 'Статус', 'Дата экспорта'])
        
        # Данные
        for i, user in enumerate(participants, 1):
            username = f"@{user.username}" if user.username else ""
            first_name = user.first_name or ""
            last_name = user.last_name or ""
            user_id = user.id
            
            # Определяем статус
            if user.bot:
                status = "Бот"
            elif user.deleted:
                status = "Удален"
            elif user.scam:
                status = "Мошенник"
            elif user.verified:
                status = "Верифицирован"
            else:
                status = "Пользователь"
            
            writer.writerow([
                i,
                first_name,
                last_name,
                username,
                user_id,
                status,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            ])
        
        csv_data = output.getvalue().encode('utf-8-sig')
        filename = f"{chat_title}_участники_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        
        return filename, csv_data, total_count
    
    def _create_excel_file(self, participants, chat_title, total_count):
        """Создает Excel файл"""
        try:
            import openpyxl
            from openpyxl.styles import Font, Alignment
            
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Участники чата"
            
            # Стили
            header_font = Font(bold=True)
            center_alignment = Alignment(horizontal='center')
            
            # Заголовки
            headers = ['№', 'Имя', 'Фамилия', 'Username', 'Telegram ID', 'Статус', 'Дата экспорта']
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=1, column=col, value=header)
                cell.font = header_font
                cell.alignment = center_alignment
            
            # Данные
            for row, user in enumerate(participants, start=2):
                username = f"@{user.username}" if user.username else ""
                first_name = user.first_name or ""
                last_name = user.last_name or ""
                
                # Определяем статус
                if user.bot:
                    status = "Бот"
                elif user.deleted:
                    status = "Удален"
                elif user.scam:
                    status = "Мошенник"
                elif user.verified:
                    status = "Верифицирован"
                else:
                    status = "Пользователь"
                
                ws.cell(row=row, column=1, value=row-1)  # №
                ws.cell(row=row, column=2, value=first_name)
                ws.cell(row=row, column=3, value=last_name)
                ws.cell(row=row, column=4, value=username)
                ws.cell(row=row, column=5, value=user.id)
                ws.cell(row=row, column=6, value=status)
                ws.cell(row=row, column=7, value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            
            # Автоширина
            for column in ws.columns:
                max_length = 0
                column_letter = column[0].column_letter
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                ws.column_dimensions[column_letter].width = adjusted_width
            
            # Сохраняем
            output = io.BytesIO()
            wb.save(output)
            output.seek(0)
            
            filename = f"{chat_title}_участники_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
            
            return filename, output.getvalue(), total_count
            
        except ImportError:
            raise Exception("openpyxl не установлен")
        except Exception as e:
            raise Exception(f"Ошибка создания Excel: {e}")