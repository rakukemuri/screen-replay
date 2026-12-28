"""Interface language: English (built in) and Russian.

tr("English text") returns the text in the chosen language. Keys are the English strings themselves,
including {placeholders} for .format(). The language is chosen in Settings → Appearance and is read once
at start (main.py calls set_language before the window is built)
"""
from __future__ import annotations

import re

LANG = "en"

RU: dict[str, str] = {
    "config.toml has an error, default settings are used: {msg}":
        "В config.toml ошибка, используются настройки по умолчанию: {msg}",
    # navigation and status
    "Home": "Главная",
    "instant replay for your desktop": "мгновенный повтор экрана",
    "Library": "Библиотека",
    "Gallery": "Галерея",
    "Settings": "Настройки",
    "SETTINGS": "НАСТРОЙКИ",
    "Capture": "Захват",
    "Storage & export": "Хранение и экспорт",
    "Appearance": "Вид",
    "Hotkeys": "Горячие клавиши",
    "Advanced": "Дополнительно",
    "Quick save": "Быстрое сохранение",
    "Log": "Лог",
    # about page and updates
    "About": "О программе",
    "Version {v}": "Версия {v}",
    "Check for updates": "Проверить обновления",
    "Update": "Обновить",
    "Open on GitHub": "Открыть на GitHub",
    "Change history": "История изменений",
    "installed": "установлена",
    "The change history was not found": "История изменений не найдена",
    "Updates are downloaded from GitHub": "Обновления скачиваются с GitHub",
    "Checking for updates…": "Проверяю обновления…",
    "You have the latest version": "У вас последняя версия",
    "Version {v} is available": "Доступна версия {v}",
    "What's new in {v}": "Что нового в {v}",
    "Version {v} is downloaded": "Версия {v} скачана",
    "The program will close, update and open again. The replay buffer starts from zero, saved clips stay":
        "Программа закроется, обновится и откроется снова. Буфер повтора начнётся заново, сохранённые клипы останутся",
    "Download manually from GitHub": "Скачать вручную с GitHub",
    "Installing the update…": "Устанавливаю обновление…",
    "Could not check for updates: {msg}": "Не удалось проверить обновления: {msg}",
    "Could not download the update: {msg}": "Не удалось скачать обновление: {msg}",
    "Could not start the update: {msg}": "Не удалось запустить обновление: {msg}",
    "Wait until the clip is saved, then install the update": "Дождитесь сохранения клипа, затем установите обновление",
    "Light mode": "Светлая тема",
    "Dark mode": "Тёмная тема",
    "Starting…": "Запуск…",
    "Finishing the previous session, the program will open in a few seconds…": "Завершаю прошлый сеанс, программа откроется через несколько секунд…",
    "Starting": "Запуск",
    "Launching OBS…": "Запускаю OBS…",
    "Stopped": "Остановлено",
    "OBS is not running": "OBS не запущен",
    "Restart OBS": "Перезапустить OBS",
    "OBS restarted, the replay buffer is recording": "OBS перезапущен, буфер записывается",
    "Connecting": "Подключение",
    "Waiting for OBS…": "Жду OBS…",
    "Paused": "Пауза",
    "Buffer is not recording": "Буфер не пишет",
    "Recording": "Запись",
    "Last {mins} min kept": "Последние {mins} мин",
    "Open": "Открыть",
    "A clip is already being saved": "Клип уже сохраняется",
    "Could not start OBS: {msg}": "Не удалось запустить OBS: {msg}",
    "Save failed: {msg}": "Не удалось сохранить: {msg}",
    "Could not apply settings: {msg}": "Не удалось применить настройки: {msg}",
    "Restart replay buffer?": "Перезапустить буфер?",
    "Changing the {what} requires restarting the replay buffer.\n\nEverything recorded so far (up to {buf} min) "
    "will be cleared. Save a clip first if you need it.\n\nApply now?":
        "Чтобы изменить {what}, нужно перезапустить буфер.\n\nВсё записанное (до {buf} мин) будет удалено. "
        "Если нужно, сначала сохрани клип.\n\nПрименить сейчас?",
    "Settings saved": "Настройки сохранены",
    "Settings applied, recording continues": "Настройки применены, запись продолжается",
    "Settings applied, replay buffer restarted": "Настройки применены, буфер перезапущен",
    "Settings applied": "Настройки применены",
    "frame rate": "частоту кадров", "resolution": "разрешение", "scaling": "масштабирование",
    "codec": "кодек", "quality": "качество", "rate control": "режим битрейта", "encoder preset": "пресет кодировщика",
    "bitrate": "битрейт", "keyframe interval": "интервал ключевых кадров", "x264 preset": "пресет x264",
    "buffer length": "длину буфера", "buffer memory": "память буфера",
    "display with a different resolution": "экран с другим разрешением",
    "{m} min {s} s": "{m} мин {s} с",
    "{m} min": "{m} мин",
    "{s} s": "{s} с",
    "Requested {req}, but the buffer only had {got} - saved everything available: {name}":
        "Запрошено {req}, но в буфере было только {got} - сохранено всё что есть: {name}",
    "Saved {dur}: {name}": "Сохранено {dur}: {name}",

    "Live preview of the recorded screen": "Живое превью записываемого экрана",
    "No preview": "Нет превью",

    # home
    "Display to record": "Какой экран записывать",
    "Primary display": "Основной экран",
    "{n}.  not connected": "{n}.  не подключён",
    "(primary)": "(основной)",
    "Save the last": "Записать последние",
    " min": " мин",
    "Save clip": "Сохранить клип",
    "Saving…": "Сохраняю…",
    "Recent clips": "Последние клипы",
    "View all": "Все клипы",
    "Saved clips will appear here": "Здесь появятся сохранённые клипы",
    "Hotkey: {key}  ·  saves the selected length from anywhere":
        "Горячая клавиша: {key}  ·  сохраняет выбранную длину откуда угодно",
    "No hotkey set (Advanced → Save hotkey)": "Горячая клавиша не задана (Дополнительно → Клавиша сохранения)",
    "Starting OBS…": "Запускаю OBS…",
    "OBS is running, connecting…": "OBS запущен, подключаюсь…",
    "Connected, replay buffer is paused": "Подключено, буфер на паузе",
    "Recording replay buffer": "Буфер записывается",
    "Replay buffer": "Буфер повтора",
    "Keep {buf} min": "Хранить {buf} мин",
    "RAM ≈ {gb} GB of {ram} GB": "ОЗУ ≈ {gb} ГБ из {ram} ГБ",
    "RAM ≈ {gb} GB": "ОЗУ ≈ {gb} ГБ",
    "Keeping {buf} min in memory": "В памяти {buf} мин",
    "RAM up to ≈ {gb:.1f} GB": "ОЗУ до ≈ {gb:.1f} ГБ",
    " of {ram:.0f} GB": " из {ram:.0f} ГБ",
    "Desktop audio on": "Звук системы вкл",
    "Desktop audio off": "Звук системы выкл",
    "Mic on": "Микрофон вкл",
    "Mic off": "Микрофон выкл",

    # log
    "Copy": "Копировать",
    "Clear": "Очистить",
    "Open log folder": "Папка логов",

    # settings
    "Dark": "Тёмная",
    "Light": "Светлая",
    "Theme": "Тема",
    "Layout": "Компоновка",
    "Status": "Статус",
    "Hotkey": "Горячая клавиша",
    "saves the clip from anywhere": "сохранить клип из любого окна",
    "Clip": "Клип",
    "Audio mix": "Микс звука",
    "Encoder": "Кодировщик",
    "Discord on its own track": "Discord пишется на отдельную дорожку",
    "Discord is not recorded separately": "Discord отдельно не записывается",
    "Trim": "Обрезка",
    "Monitor": "Монитор",
    "Split": "Сплит",
    "HUD": "HUD",
    "Type": "Типо",
    "Bento": "Бенто",
    "min": "мин",
    "Three Y2K looks, each with a dark and a light mode": "Три Y2K-оформления, у каждого тёмный и светлый режим",
    "Switches instantly": "Меняется сразу",
    "Style": "Оформление",
    "Changes only colors and the look of panels and buttons, the layout stays the same":
        "Меняет только цвета и вид панелей и кнопок, расположение остаётся прежним",
    "Language": "Язык",
    "Applies after restarting the app": "Применится после перезапуска программы",
    "English": "English",
    "Display": "Экран",
    "Which monitor is recorded": "Какой монитор записывается",
    "Windows Graphics Capture": "Windows Graphics Capture",
    "DXGI duplication": "Дублирование DXGI",
    "Automatic (OBS decides)": "Автоматически (выбирает OBS)",
    "Capture method": "Способ захвата",
    "WGC works with HDR and any GPU. DXGI is lighter, but may give a black screen":
        "WGC работает с HDR и любой видеокартой. DXGI легче, но может дать чёрный экран",
    "{n} fps": "{n} кадр/с",
    "{n} fps (as the display)": "{n} кадр/с (как у экрана)",
    "Frame rate": "Частота кадров",
    "The list follows the refresh rate of the display": "Список зависит от частоты обновления экрана",
    "Above 60 fps loads the graphics card more and needs a higher bitrate":
        "Больше 60 кадр/с сильнее нагружает видеокарту и требует битрейт выше",
    "On this version of Windows only DXGI duplication gives more than 60 fps":
        "В этой версии Windows больше 60 кадр/с даёт только способ захвата DXGI",
    "Native": "Как у экрана",
    "Output resolution": "Разрешение записи",
    "Downscaled with bilinear filter, aspect ratio is kept": "Уменьшается билинейным фильтром, пропорции сохраняются",
    "Show mouse cursor": "Показывать курсор мыши",
    "Sound": "Звук",
    "Whole buffer": "Весь буфер",
    "Video": "Видео",
    "Each source is recorded separately, its volume can be changed later in the editor":
        "Каждый источник пишется отдельно, громкость можно изменить позже в редакторе",
    "Recording volume, 0–200 %. The bar inside shows the live level. Double-click resets":
        "Громкость записи, 0–200 %. Полоска внутри показывает текущий уровень. Двойной клик сбрасывает",
    "Record system sound": "Записывать звук системы",
    "What you hear: games, browser, calls": "То, что ты слышишь: игры, браузер, звонки",
    "Record microphone": "Записывать микрофон",
    "Off by default": "По умолчанию выключено",
    "Record Discord separately": "Записывать Discord отдельно",
    "Components": "Компоненты",
    "Downloaded once into the program folder": "Скачиваются один раз в папку программы",
    "Install": "Установить",
    "Records the screen in the background. The newest portable version from the official GitHub, about {mb} MB":
        "Записывает экран в фоне. Последняя портативная версия с официального GitHub, около {mb} МБ",
    "Installed, {v}": "Установлена, {v}",
    "Remove": "Удалить",
    "Closes OBS and deletes the downloaded OBS folder. You can install it again":
        "Закрывает OBS и удаляет скачанную папку OBS. Потом её можно установить заново",
    "Remove OBS?": "Удалить OBS?",
    "OBS will be closed and its folder deleted, together with everything in the replay buffer.\n\n"
    "Saved clips stay. The program cannot record until you install OBS again.\n\nRemove now?":
        "OBS будет закрыт, а его папка удалена вместе со всем, что сейчас в буфере.\n\n"
        "Сохранённые клипы останутся. Пока OBS не установлен заново, программа не может записывать.\n\n"
        "Удалить сейчас?",
    "Removing…": "Удаление…",
    "OBS removed. Install it again here when you need it": "OBS удалён. Установить его заново можно здесь",
    "Could not remove OBS: {msg}": "Не удалось удалить OBS: {msg}",
    "Installed": "Установлена",
    "Not installed": "Не установлена",
    "Unpacking…": "Распаковка…",
    "Downloading {p}%": "Скачивание {p}%",
    "Could not install": "Не удалось установить",
    "Could not download": "Не удалось скачать",
    "Speech recognition": "Распознавание речи",
    "The model for subtitles in the editor. Runs on this PC, nothing is sent anywhere":
        "Модель для субтитров в редакторе. Работает на этом компьютере, ничего никуда не отправляется",
    "99 languages, fast on the graphics card": "99 языков, быстрая на видеокарте",
    "99 languages, the most accurate Whisper, slower and needs more video memory":
        "99 языков, самая точная Whisper, медленнее и требует больше видеопамяти",
    "Russian and English, made for Russian speech, small and runs on the processor":
        "Русский и английский, сделана для русской речи, лёгкая, работает на процессоре",
    "25 European languages incl. Russian, fast on the processor":
        "25 европейских языков, включая русский, быстрая на процессоре",
    "{gb} GB": "{gb} ГБ",
    "{mb} MB": "{mb} МБ",
    "{size} + components {extra}": "{size} + компоненты {extra}",
    "+ components {extra}": "+ компоненты {extra}",
    "Russian and English": "Русский и английский",
    "Recommended for Russian, English is supported": "Рекомендуется для русского, поддерживается английский",
    "99 languages": "99 языков",
    "25 languages": "25 языков",
    "Sber": "Сбер",
    "Selected": "Выбрана",
    "Select": "Выбрать",
    "Download": "Скачать",
    "Not downloaded": "Не скачана",
    "Selected, not downloaded": "Выбрана, не скачана",
    "Installing components…": "Устанавливаю компоненты…",
    "OBS is not installed yet. Install it in Settings > Advanced":
        "OBS ещё не установлена. Установи её в Настройки > Дополнительно",
    "OBS Studio is required": "Нужна OBS Studio",
    "Screen Replay records the screen with OBS Studio and cannot record without it.\n\n"
    "OBS is a separate free program by other authors with its own license (GNU GPL), so it is not part of "
    "Screen Replay and is downloaded from its official GitHub, about {mb} MB.\n\n"
    "Already have OBS? Nothing happens to it. Screen Replay downloads its own copy into its own folder and uses "
    "only that one. Your OBS, its settings, scenes and recordings are not used or changed, and both can run at "
    "the same time.":
        "Screen Replay записывает экран с помощью OBS Studio, без неё запись не работает.\n\n"
        "OBS - отдельная бесплатная программа других авторов со своей лицензией (GNU GPL), поэтому она не входит в "
        "Screen Replay и скачивается с официального GitHub, около {mb} МБ.\n\n"
        "Уже пользуетесь OBS? С ней ничего не случится. Screen Replay скачивает отдельную копию в свою папку и "
        "работает только с ней. Ваша OBS, её настройки, сцены и записи не используются и не меняются, обе могут "
        "работать одновременно.",
    "Download OBS": "Скачать OBS",
    "Install it myself": "Установить самому",
    "Install OBS yourself": "Как установить OBS самостоятельно",
    "1. Open the OBS page and download the file OBS-Studio-{v}-Windows-x64.zip, a newer version is fine too. "
    "Take the ZIP, not the Installer":
        "1. Откройте страницу OBS и скачайте файл OBS-Studio-{v}-Windows-x64.zip, подойдёт и более новая версия. "
        "Нужен именно ZIP, а не Installer",
    "2. Unpack it into its own folder inside the program folder, so that this file is there:":
        "2. Распакуйте его в отдельную папку внутри папки программы, чтобы получился такой файл:",
    "3. Press Check. The program finds OBS by itself and starts recording":
        "3. Нажмите \"Проверить\". Программа сама найдёт OBS и начнёт запись",
    "Do not move or copy an OBS you already use here: the program changes the settings of the OBS in its "
    "folder and can delete it":
        "Не переносите и не копируйте сюда OBS, которой уже пользуетесь: у OBS в своей папке программа меняет "
        "настройки и может её удалить",
    "OBS page": "Страница OBS",
    "Program folder": "Папка программы",
    "Check": "Проверить",
    "OBS is not found. The program folder must contain a folder with bin\\64bit\\obs64.exe in it":
        "OBS не найдена. В папке программы должна быть папка, а в ней bin\\64bit\\obs64.exe",
    "Later": "Позже",
    "OBS installed, starting the replay buffer": "OBS установлена, запускаю буфер",
    "Downloading OBS Studio from its official GitHub…": "Скачиваю OBS Studio с официального GitHub…",
    "Could not download OBS: {msg}\n\nYou can install it later in Settings > Advanced > Components":
        "Не удалось скачать OBS: {msg}\n\nЕё можно установить позже: Настройки > Дополнительно > Компоненты",
    "Speech is recognised on this PC, nothing is sent anywhere. The model {name} is not downloaded yet (about {gb} GB, the model can be changed in Settings > Advanced). Download now?":
        "Речь распознаётся на этом компьютере, ничего никуда не отправляется. Модель {name} ещё не скачана "
        "(около {gb} ГБ, модель можно сменить в Настройки > Дополнительно). Скачать сейчас?",
    "Record an app separately": "Записывать приложение отдельно",
    "Discord (default)": "Discord (по умолчанию)",
    "The app whose sound is recorded on its own track (Discord by default)":
        "Приложение, звук которого пишется на отдельную дорожку (по умолчанию Discord)",
    "Captures Discord.exe on its own track": "Захватывает Discord.exe на отдельную дорожку",
    "Refresh devices": "Обновить устройства",
    "Default": "По умолчанию",
    "File names": "Имена файлов",
    "Tokens: {tokens}. If a name exists, _2, _3… is added": "Подстановки: {tokens}. Если имя занято, добавляется _2, _3…",
    "Saved clips": "Сохранённые клипы",
    "Edited clips": "Отредактированные клипы",
    "Example: {name}": "Пример: {name}",
    "Storage": "Хранение",
    "Folders": "Папки",
    "Recordings folder": "Папка записей",
    "Where saved replays go": "Куда сохраняются клипы",
    "Edited clips folder": "Папка отредактированных",
    "Where trimmed and cropped clips go": "Куда сохраняются обрезанные и кадрированные клипы",
    "Browse": "Обзор",
    "Choose folder": "Выбери папку",
    "Precise cut in the editor": "Точная обрезка в редакторе",
    "Off: the cut snaps to the nearest keyframe (up to 1 s)": "Если выключено, обрезка прилипает к ближайшему ключевому кадру (до 1 с)",
    "Keep full buffer file": "Хранить полный файл буфера",
    "Also keep the whole buffer next to every clip": "Рядом с каждым клипом сохранять весь буфер",
    "Replay buffer and quality": "Буфер и качество",
    "Buffer length": "Длина буфера",
    "How far back you can save": "Насколько далеко назад можно сохранить",
    "RAM up to ≈ {gb:.1f} GB": "ОЗУ до ≈ {gb:.1f} ГБ",
    "Codec": "Кодек",
    "Encoded on the GPU with NVENC": "Кодируется на видеокарте через NVENC",
    "H.264 (most compatible)": "H.264 (самый совместимый)",
    "HEVC / H.265 (smaller files)": "HEVC / H.265 (файлы меньше)",
    "AV1 (smallest files)": "AV1 (самые маленькие файлы)",
    "Your graphics card cannot encode this format": "Твоя видеокарта не умеет кодировать этот формат",
    "Quality": "Качество",
    "Higher quality means bigger files": "Чем выше качество, тем больше файлы",
    "Best": "Лучшее", "High": "Высокое", "Balanced": "Сбалансированное", "Compact": "Компактное",
    "{mbps} Mbit/s": "{mbps} Мбит/с",
    "CQ {q} (old setting)": "CQ {q} (старая настройка)",
    "{codec}, {fps} fps: Full HD {a}, 1440p {b}, 4K {c} Mbit/s": "{codec}, {fps} кадр/с: Full HD {a}, 1440p {b}, 4K {c} Мбит/с",
    "Saving clips": "Сохранение клипов",
    "Save hotkey": "Клавиша сохранения",
    "Works system-wide, even in fullscreen games": "Работает везде, даже в полноэкранных играх",
    "Press a key combination": "Нажми сочетание клавиш",
    "Default clip length": "Длина клипа по умолчанию",
    "{m} min": "{m} мин",
    "Discard": "Отменить",
    "Apply": "Применить",
    "Windows": "Windows",
    "Start with Windows": "Запускать вместе с Windows",
    "Starts hidden in the tray and keeps the buffer ready": "Запускается свёрнутой в трей, буфер сразу готов",
    "Keep running in the tray": "Оставаться в трее",
    "The close button hides the window, recording goes on. Quit from the tray icon menu":
        "Крестик прячет окно, запись продолжается. Выход - через меню значка в трее",
    "Open Screen Replay": "Открыть Screen Replay",
    "Quit": "Выход",
    "Still recording in the background. Right-click the tray icon to quit":
        "Запись продолжается в фоне. Выйти - правой кнопкой по значку в трее",
    "You have unsaved changes": "Есть несохранённые изменения",
    "All changes saved": "Все изменения сохранены",
    "Hotkey not supported: {e}": "Такая клавиша не поддерживается: {e}",

    "←/→ seek 5 s, Shift+←/→ 1 s": "←/→ перемотка на 5 с, Shift+←/→ на 1 с",
    "The clip is still loading": "Клип ещё загружается",
    "Export failed: {e}": "Экспорт не удался: {e}",
    "{name} is not there any more": "Файла {name} больше нет",
    "Clips cannot be saved to {folder}: {e}": "В папку {folder} нельзя сохранять клипы: {e}",
    "Folder {folder} is not available now, clips go to {other}":
        "Папка {folder} сейчас недоступна, клипы сохраняются в {other}",
    "The chosen display is on again and is being recorded": "Выбранный экран снова включён и записывается",
    "The size of the picture stays the same until OBS restarts": "Размер кадра не изменится до перезапуска OBS",
    "Could not save the settings: {e}": "Не удалось сохранить настройки: {e}",
    # library
    "%d %b %Y, %H:%M": "%d.%m.%Y, %H:%M",
    "KB": "КБ",
    "B": "Б",
    "reading…": "чтение…",
    "cannot be read": "не читается",
    "EDITED": "ИЗМЕНЁН",
    "Show in folder": "Показать в папке",
    "Folder": "Папка",
    "Rename": "Переименовать",
    "Delete": "Удалить",
    "Delete {n} clips": "Удалить клипы ({n})",
    "Rename clip": "Переименовать клип",
    "New name:": "Новое имя:",
    "Move to the Recycle Bin?": "Переместить в корзину?",
    "Could not delete:\n": "Не удалось удалить:\n",
    "Open folder": "Открыть папку",
    "All": "Все",
    "Replays": "Записи",
    "Edited": "Изменённые",
    "Search clips": "Поиск клипов",
    "Newest first": "Сначала новые",
    "Oldest first": "Сначала старые",
    "Largest": "Самые большие",
    "Longest": "Самые длинные",
    "Name": "По имени",
    "No clips yet.\nPress “Save clip” on the Home page or use the hotkey":
        "Клипов пока нет.\nНажми «Сохранить клип» на главной или используй горячую клавишу",

    # player / editor
    "Back to gallery (Esc)": "Назад в галерею (Esc)",
    "Delete clip": "Удалить клип",
    "Play / pause (Space)": "Пуск / пауза (пробел)",
    "Mute": "Выключить звук",
    "Unmute": "Включить звук",
    "Preview volume": "Громкость предпросмотра",
    "Set start at the playhead (I)": "Начало на месте курсора (I)",
    "Set end at the playhead (O)": "Конец на месте курсора (O)",
    "Start. Type a time (e.g. 1:05.5) and press Enter, Up/Down nudge 0.1 s":
        "Начало. Введи время (например 1:05.5) и нажми Enter, стрелки вверх/вниз двигают на 0.1 с",
    "End. Type a time (e.g. 1:05.5) and press Enter, Up/Down nudge 0.1 s":
        "Конец. Введи время (например 1:05.5) и нажми Enter, стрелки вверх/вниз двигают на 0.1 с",
    "Length of the selected part": "Длина выбранного куска",
    "Crop": "Кадрирование",
    "Reset": "Сбросить",
    "Crop: {mode}": "Кадрирование: {mode}",
    ". Drag the frame on the video, drag corners to resize": ". Двигай рамку на видео, тяни за углы чтобы изменить размер",
    "No crop": "Без кадрирования",
    "Free": "Свободно",
    "9:16 (vertical)": "9:16 (вертикально)",
    "1:1 (square)": "1:1 (квадрат)",
    "Reset trim, crop and audio mix": "Сбросить обрезку, кадр и микс звука",
    "Export": "Экспорт",
    "Export quality": "Качество экспорта",
    "Original quality": "Исходное качество",
    "Discord (up to 20 MB)": "Discord (до 20 МБ)",
    "MB": "МБ",
    "GB": "ГБ",
    "Too long for Discord: even 480p would look bad, shorten the clip": "Слишком длинный для Discord: даже в 480p будет плохо, укоротите клип",
    "Save the selected part as a new clip": "Сохранить выбранный кусок как новый клип",
    "Cancel": "Отмена",
    "System": "Система",
    "Mic": "Микрофон",
    "Discord": "Discord",
    "{name}: click to mute / unmute in the export": "{name}: клик - заглушить / вернуть в экспорте",
    "{name} volume, 0–200 %. Click anywhere to jump, double-click to reset. Preview plays up to 100 %, "
    "the export applies the full value":
        "Громкость: {name}, 0–200 %. Клик ставит значение, двойной клик сбрасывает. В предпросмотре звучит "
        "максимум 100 %, в экспорт идёт полное значение",
    "Double-click to reset to 100 %": "Двойной клик - сброс на 100 %",
    "Cannot play this file: {e}": "Не получается воспроизвести файл: {e}",
    "Nothing to export: set start/end, a crop or audio volumes": "Нечего экспортировать: задай обрезку, кадр или громкость",
    "Export cancelled": "Экспорт отменён",
    "Export failed, see the log": "Экспорт не удался, подробности в логе",
    "Saved {name}": "Сохранено: {name}",
    # subtitles from speech
    "Subtitles": "Субтитры",
    "Subtitles from speech": "Субтитры из речи",
    "Subtitles are on and will be burned into the export. Click to hide them":
        "Субтитры включены и будут вшиты в экспорт. Нажми, чтобы убрать",
    "Subtitles are hidden. Click to show them": "Субтитры скрыты. Нажми, чтобы показать",
    "Subtitles from speech: click to recognise the mic, Discord and system sound":
        "Субтитры из речи: нажми, чтобы распознать микрофон, Discord и звук системы",
    "System sound": "Звук системы",
    "Speech subtitles": "Субтитры речи",
    "System sound subtitles": "Субтитры звука системы",
    "No speech found in the clip": "В клипе речь не найдена",
    "Subtitles: drag to move, drag an edge or a corner to resize (the height sets the text size), "
    "double-click to reset":
        "Субтитры: перетащи, чтобы переместить, тяни за край или угол, чтобы изменить размер "
        "(высота задаёт размер текста), двойной клик - вернуть по умолчанию",
    "Subtitle options": "Настройки субтитров",
    "Subtitles: drag the area to move it (it snaps to the center), drag a corner to resize the text, "
    "drag a side to change the line width, double-click to reset":
        "Субтитры: тяни за область, чтобы переместить (по центру она прилипает), за угол - размер текста, "
        "за бок - ширину строки, двойной клик - вернуть по умолчанию",
    "Subtitles appear here": "Здесь будут субтитры",
    "Subtitles: drag to move, drag a corner to resize the text, drag a side to change the line width, "
    "double-click to reset":
        "Субтитры: перетащи, чтобы переместить, тяни за угол, чтобы изменить размер текста, за бок - ширину "
        "строки, двойной клик - вернуть по умолчанию",
    "Installing speech recognition…": "Устанавливаю распознавание речи…",
    "Downloading the speech model…": "Скачиваю модель распознавания…",
    "Loading the speech model…": "Загружаю модель распознавания…",
    "Recognising speech on the GPU…": "Распознаю речь на видеокарте…",
    "Recognising speech on the CPU (slower)…": "Распознаю речь на процессоре (медленнее)…",
    "Recognising speech…": "Распознаю речь…",
    "Stop recognition": "Остановить распознавание",
    "Recognise again": "Распознать заново",
    "Recognise speech": "Распознать речь",
    "Show on the video and burn into the export": "Показывать на видео и вшивать в экспорт",
    "Edit text…": "Править текст…",
    "Speech language": "Язык речи",
    "Speech language (this model detects it itself)": "Язык речи (модель определяет сама)",
    "Speech language: {name}, from the next recognition on": "Язык речи: {name}, сработает при следующем распознавании",
    "Speech language: {name}. The current subtitles were not changed": "Язык речи: {name}. Текущие субтитры не изменились",
    "Detect automatically": "Определять автоматически",
    "Russian": "Русский",
    "English": "English",
    "Speech model": "Нейросеть",
    "Not downloaded. Download it in Settings > Advanced": "Не скачана. Скачать можно в Настройки > Дополнительно",
    "{name} will be used for the next recognition": "{name} сработает при следующем распознавании",
    "{name} selected. The current subtitles were not changed": "Выбрана {name}. Текущие субтитры не изменились",
    "Voices": "Голоса",
    "Mic (me)": "Микрофон (я)",
    "Turn on at least one voice: Mic or Discord": "Включи хотя бы один голос: микрофон или Discord",
    "Turn on at least one source: Mic, Discord or System sound":
        "Включи хотя бы один источник: микрофон, Discord или звук системы",
    "Speech is recognised on this PC, nothing is sent anywhere. The first time the program downloads the "
    "recognition components (about 1.2 GB) and the Whisper model (about 1.6 GB). Download now?":
        "Речь распознаётся на этом ПК, ничего никуда не отправляется. В первый раз программа скачает "
        "компоненты распознавания (около 1.2 GB) и модель Whisper (около 1.6 GB). Скачать сейчас?",
    "Subtitles ready: {n} lines": "Субтитры готовы: строк {n}",
    "No speech found on the mic and Discord tracks": "На дорожках микрофона и Discord речь не найдена",
    "Recognition stopped": "Распознавание остановлено",
    "Speech recognition failed, see the log": "Распознавание не удалось, подробности в логе",
    "Double-click a line to fix the text, or select several (Ctrl, Shift, Ctrl+A) to copy "
    "or edit them together. Click a time to jump there. An empty line is removed":
        "Двойной клик по строке - исправить текст. Выдели несколько (Ctrl, Shift, Ctrl+A), чтобы скопировать "
        "или править их вместе. Клик по времени - перейти туда. Пустая строка удаляется",
    "Edit": "Править",
    "Copy the text of the selected lines, or of all lines if none is selected (Ctrl+C)":
        "Скопировать текст выделенных строк, а если ничего не выделено - всех (Ctrl+C)",
    "Edit the selected lines together, or all lines if none is selected (F2)":
        "Править выделенные строки вместе, а если ничего не выделено - все (F2)",
    "Selected: {n}": "Выделено: {n}",
    "Lines copied: {n}": "Скопировано строк: {n}",
    "Edit lines: {n}": "Правка строк: {n}",
    "Each line is one subtitle, its time is on the left. Keep the number of lines. "
    "An empty line removes the subtitle":
        "Каждая строка - один субтитр, слева его время. Не меняй количество строк. "
        "Пустая строка удаляет субтитр",
    "Lines now: {k}, needed: {n}": "Сейчас строк: {k}, нужно: {n}",
    "Time": "Время",
    "Voice": "Голос",
    "Text": "Текст",
    "Delete line": "Удалить строку",
    "Delete the selected lines (Del)": "Удалить выбранные строки (Del)",
    "Done": "Готово",
}


def set_language(lang: str) -> None:
    global LANG
    LANG = "ru" if str(lang).lower().startswith("ru") else "en"


def tr(text: str) -> str:
    if LANG == "ru":
        return RU.get(text, text)
    return text


# Error texts stay English in the code and in the log; tr_error() translates them only for the screen.
# "{0}", "{1}" are the values captured by the pattern, in order
ERRORS_RU: list[tuple[str, str]] = [
    (r"OBS is not installed", "OBS не установлен"),
    (r"GitHub allows no more requests for now, try again in an hour",
     "GitHub временно не принимает запросы, попробуйте через час"),
    (r"GitHub answered with error (\d+)", "GitHub ответил ошибкой {0}"),
    (r"No connection to GitHub: (.*)", "Нет связи с GitHub: {0}"),
    (r"GitHub sent an answer the program does not understand", "GitHub прислал непонятный ответ"),
    (r"The downloaded installer is damaged, download it again", "Скачанный установщик повреждён, скачайте его ещё раз"),
    (r"This release has no installer", "В этом релизе нет установщика"),
    (r"Could not download Python (\S+): (.*)", "Не удалось скачать Python {0}: {1}"),
    (r"Could not download pip: (.*)", "Не удалось скачать pip: {0}"),
    (r"SubtitlesError: (.*)", "{0}"),
    (r"The connection to (\S+) keeps breaking, press Download again to continue: (.*)",
     "Связь с {0} постоянно обрывается, нажмите Скачать ещё раз, загрузка продолжится: {1}"),
    (r"OBS is not running\..*", "OBS не запущен"),
    (r"Replay buffer did not start\. Check the OBS log in (.+)",
     "Буфер повтора не запустился. Посмотрите журнал OBS в {0}"),
    (r"Could not stop the replay buffer to apply settings",
     "Не удалось остановить буфер повтора, чтобы применить настройки"),
    (r"OBS exited with code (-?\d+) before connecting", "OBS закрылся с кодом {0} до подключения"),
    (r"Could not connect to obs-websocket (\S+) within (\d+) s \((.*)\)\. Check the port and password in "
     r"config\.toml and that the WebSocket server is enabled in OBS",
     "Не удалось подключиться к obs-websocket {0} за {1} с ({2}). Проверьте порт и пароль в config.toml "
     "и что сервер WebSocket включён в OBS"),
    (r"Not connected to OBS", "Нет подключения к OBS"),
    (r"Connection to OBS lost \((.*)\)", "Связь с OBS потеряна ({0})"),
    (r"(.+)\. Restarting did not help, close OBS and start the program again",
     "{0}. Перезапуск не помог, закройте OBS и запустите программу заново"),
    (r"OBS started in Safe Mode \(websocket and plugins are off\)",
     "OBS запустился в безопасном режиме (websocket и плагины отключены)"),
    (r'OBS is waiting on its "Launch in Safe Mode" prompt',
     "OBS ждёт ответа на вопрос о запуске в безопасном режиме"),
    (r"OBS exited immediately with code (-?\d+)", "OBS сразу закрылся с кодом {0}"),
    (r"Request (\w+) returned code 207\..*", "OBS ещё не готов выполнить запрос {0}, попробуйте ещё раз"),
    (r"Request (\w+) returned code (\d+)\. With message: (.*)", "Запрос {0} к OBS вернул код {1}: {2}"),
    (r"Request (\w+) returned code (\d+)\.?", "Запрос {0} к OBS вернул код {1}"),
    (r"Duration must be greater than zero", "Длительность должна быть больше нуля"),
    (r"A clip is already being saved\. Wait for it to finish and try again",
     "Клип уже сохраняется. Дождитесь окончания и повторите"),
    (r"Replay buffer is not active - nothing to save", "Буфер повтора не работает - сохранять нечего"),
    (r"Could not write the clip to (.+) \((.*)\)\. Full buffer: (.+)",
     "Не удалось записать клип в {0} ({1}). Весь буфер: {2}"),
    (r"OBS did not report the saved file within (\d+) s", "OBS не сообщил о сохранённом файле за {0} с"),
    (r"ffmpeg not found: put ffmpeg\.exe into \./ffmpeg/ or install imageio-ffmpeg",
     "ffmpeg не найден: положите ffmpeg.exe в ./ffmpeg/ или установите imageio-ffmpeg"),
    (r"ffmpeg did not finish within (\d+) s and was stopped", "ffmpeg не закончил работу за {0} с и был остановлен"),
    (r"ffmpeg failed to trim the file \(code (-?\d+)\)\. Full buffer: ([^\n]+)(.*)",
     "ffmpeg не смог обрезать файл (код {0}). Весь буфер: {1}{2}"),
    (r"clip too long for Discord: the quality would be too low",
     "клип слишком длинный для Discord: качество было бы слишком низким"),
    (r"Discord export stays over the size limit", "Экспорт для Discord не укладывается в лимит размера"),
    (r"ffmpeg export failed: (.*)", "Экспорт через ffmpeg не удался: {0}"),
    (r"pip finished, but (\S+) still cannot be imported", "pip завершился, но {0} всё ещё не импортируется"),
    (r"pip install failed:(.*)", "Установка через pip не удалась:{0}"),
    (r"model (\S+): files are missing after the download", "модель {0}: после загрузки не хватает файлов"),
    (r"ffmpeg could not read audio track (\d+): (.*)", "ffmpeg не смог прочитать звуковую дорожку {0}: {1}"),
    (r"release (\S+) has no Windows x64 zip", "в релизе {0} нет архива для Windows x64"),
    (r"OBS files are still in use, close OBS and try again", "Файлы OBS ещё заняты, закройте OBS и повторите"),
    (r"obs64\.exe is not in the downloaded archive", "в загруженном архиве нет obs64.exe"),
    (r"no OBS release to download", "нет релиза OBS для загрузки"),
    (r"the download was cut off \((\d+) of (\d+) MB\)", "загрузка оборвалась ({0} из {1} МБ)"),
    (r'A file name cannot contain (.+)', "Имя файла не может содержать {0}"),
    (r"(.+) already exists", "{0} уже существует"),
    (r"empty hotkey", "пустое сочетание"),
    (r"unknown modifier: (.+)", "неизвестный модификатор: {0}"),
    (r"unknown key: (.+)", "неизвестная клавиша: {0}"),
    (r"OBS is not ready to perform the request\.?", "OBS ещё не готов выполнить запрос"),
]
_errors_re: list = []


def tr_error(msg) -> str:
    """An error text for the screen in the interface language. Unknown texts (Windows, ffmpeg output) pass as is"""
    text = str(msg)
    if LANG != "ru":
        return text
    return _tr_error(text.strip(), 0) if text.strip() else text


def _tr_error(text: str, depth: int) -> str:
    if not _errors_re:
        _errors_re.extend((re.compile(p, re.DOTALL), ru) for p, ru in ERRORS_RU)
    for rx, ru in _errors_re:
        m = rx.fullmatch(text)
        if m:  # a captured value can be another error of ours (e.g. the cause in brackets)
            vals = [g if depth >= 2 else _tr_error(g, depth + 1) for g in m.groups()]
            return ru.format(*vals)
    return text


def tr_count(n: int, word: str) -> str:
    """'5 clips' / '5 клипов' with the right plural form"""
    if LANG == "ru":
        forms = {"clip": ("клип", "клипа", "клипов")}.get(word, (word, word, word))
        k = 0 if n % 10 == 1 and n % 100 != 11 else 1 if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 2
        return f"{n} {forms[k]}"
    return f"{n} {word}{'' if n == 1 else 's'}"
