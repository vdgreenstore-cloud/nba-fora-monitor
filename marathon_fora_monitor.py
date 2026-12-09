#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Мониторинг фор (гандикапов) на матчи NBA у букмекера Marathonbet.

Что делает:
  1. Скачивает страницу https://old.marathonbet.ru/su/popular/Basketball/NBA+-+69367
     (старое зеркало: с 07.12.2026 основной сайт www.marathonbet.ru перешёл
     на новый дизайн без статической разметки купонов)
  2. По каждой игре извлекает главную фору и коэффициенты на неё
  3. Сравнивает с предыдущим запуском и построчно записывает по каждой игре,
     изменилась линия или нет. Изменением считается только сдвиг ФОРЫ;
     коэффициенты записываются в историю, но их движение не считается
     изменением:
        - в читаемый лог   log.txt (пересобирается из history.csv со
          схлопыванием длинных серий «без изменений»)
        - в историю        history.csv (открывается в Excel)
  4. Текущий снимок хранит в state.json
  5. Строит отчёты report.txt (🔴 = сдвиг форы) и report.html (сдвиг форы
     выделен красной строкой) — по каждой игре от появления до начала матча
  6. Ведёт архив изменений по игровым дням: data/изменения/ГГГГ-ММ-ДД.txt —
     только игры со сдвигами форы за каждый игровой день; после завершения
     матча в конце его блока появляется итоговый счёт (с пометкой об овертайме)
  7. Ведёт полные отчёты по игровым дням: data/report/Д.М.txt (5.11.txt, 6.11.txt…)
     — все игры дня от появления в линии до закрытия линии (начала матча)
  8. Схлопывает длинные периоды без изменений: если фора не менялась 2 часа
     и дольше, промежуточные проверки «без изменений» убираются — остаётся
     последнее изменение и строка «··· далее N проверок без изменений…».
     Работает в отчётах (report.txt, report.html, data/report/…)
     и в журнале log.txt
  9. Шлёт уведомление в Telegram-канал, когда фора 1 проходит через
     ноль «минус → плюс» (например −1.5 → +1.5); включается секретами
     TG_TOKEN и TG_CHAT (на GitHub), журнал отправок — data/tg_log.txt
 10. Раз в день шлёт в тот же Telegram-канал сводку игр, где фора 1 прошла
     через ноль «минус → плюс»: полные карточки этих игр за игровой день
     (все проверки, 🔄 на строке перехода, ✅ итоговый счёт) — отправка
     после 10:00 МСК (TG_DAILY_HOUR), когда все матчи дня завершились
     и найдены их итоговые счёты
 11. Шлёт напоминание в Telegram за 30 минут (TG_FLIP_REMIND_BEFORE)
     до начала матча, в котором фора 1 проходила через ноль «минус →
     плюс»: карточка игры на момент отправки (все проверки, 🔄 на строке
     перехода, без итогового счёта). Если к этому моменту фора вернулась
     на минус — напоминание отменяется

Режимы:
  python3 marathon_fora_monitor.py --once                  одна проверка
  python3 marathon_fora_monitor.py --once --force          проверка без ожидания слота
  python3 marathon_fora_monitor.py --loop                  вечный цикл (каждые 30 мин)
  python3 marathon_fora_monitor.py --loop --interval 600   свой интервал в секундах

Точное расписание: проверка линии выполняется ОДИН раз в получасовой интервал
(:00–:29 и :30–:59 МСК). GitHub Actions может будить скрипт хоть каждые 5 минут
(его расписание срабатывает с задержками и иногда пропускает слоты) — лишние
запуски сразу завершаются без обращения к сайту. Флаг --force (или переменная
окружения FORCE_CHECK=1) выполняет проверку немедленно, не дожидаясь слота.

Зависимости: только стандартная библиотека Python 3.8+.
"""

import argparse
import csv
import gzip
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

# Источник линии — старое зеркало Marathonbet: разметка «bg coupon-row»
# там прежняя, и текущий парсер читает её без изменений. Основной сайт
# www.marathonbet.ru с 07.12.2026 отдаёт новую вёрстку без статических
# купонов (парсер находит 0 матчей), поэтому используем old.marathonbet.ru.
DEFAULT_URL = ("https://old.marathonbet.ru/su/popular/Basketball/"
               "NBA+-+69367?lid=15577646")
DEFAULT_INTERVAL = 1800  # 30 минут
DEFAULT_TIMEOUT = 40
DEFAULT_RETRIES = 3
# точное расписание «раз в 30 минут»: линия проверяется один раз в получасовой
# слот (:00–:29, :30–:59), лишние запуски завершаются сразу
CHECK_SLOT_MINUTES = 30

MSK = timezone(timedelta(hours=3))  # московское время, без перехода на летнее

# Публичный API ESPN — итоговые счёты завершившихся матчей NBA
ESPN_SCOREBOARD = ("http://site.api.espn.com/apis/site/v2/sports/"
                   "basketball/nba/scoreboard?dates={date}")
# сколько часов после начала матча ждём, прежде чем искать итог (примерно
# длится матч 2-2.5 часа, плюс возможный овертайм и перерывы)
GAME_OVER_AFTER = timedelta(hours=2, minutes=40)
# сколько раз можно пытаться найти счёт матча, прежде чем перестать
SCORE_MAX_TRIES = 8

# русские названия команд у Marathonbet -> каноничные аббревиатуры
TEAM_ABBR = {
    "Атланта Хокс": "ATL",
    "Бостон Селтикс": "BOS",
    "Бруклин Нетс": "BKN",
    "Шарлотт Хорнетс": "CHA",
    "Чикаго Буллз": "CHI",
    "Кливленд Кавальерс": "CLE",
    "Даллас Маверикс": "DAL",
    "Денвер Наггетс": "DEN",
    "Детройт Пистонс": "DET",
    "Голден Стэйт Уорриорз": "GSW",
    "Хьюстон Рокетс": "HOU",
    "Индиана Пэйсерс": "IND",
    "Лос-Анджелес Клипперс": "LAC",
    "Лос-Анджелес Лейкерс": "LAL",
    "Мемфис Гриззлис": "MEM",
    "Майами Хит": "MIA",
    "Милуоки Бакс": "MIL",
    "Миннесота Тимбервулвз": "MIN",
    "Нью-Орлеан Пеликанс": "NOP",
    "Нью-Йорк Никс": "NY",
    "Оклахома-Сити Тандер": "OKC",
    "Орландо Мэджик": "ORL",
    "Филадельфия 76-е": "PHI",
    "Финикс Санз": "PHX",
    "Портленд Трэйл Блэйзерс": "POR",
    "Сакраменто Кингз": "SAC",
    "Сан-Антонио Сперс": "SAS",
    "Торонто Рэпторс": "TOR",
    "Юта Джаз": "UTA",
    "Вашингтон Уизардс": "WAS",
}

# разные варианты аббревиатур в фидах ESPN -> каноничные (как в TEAM_ABBR)
ESPN_ABBR_ALIAS = {
    "WAS": "WAS", "WSH": "WAS",
    "GSW": "GSW", "GS": "GSW", "GG": "GSW",
    "NOP": "NOP", "NO": "NOP", "NOR": "NOP",
    "SAS": "SAS", "SA": "SAS",
    "UTA": "UTA", "UTAH": "UTA",
    "NYK": "NY", "NY": "NY",
    "PHO": "PHX", "PHX": "PHX",
    "CHO": "CHA", "CHA": "CHA",
    "BKN": "BKN", "BRK": "BKN",
    "SAN": "SAS",
}

CSV_COLUMNS = [
    "время проверки", "id матча", "матч", "начало (МСК)",
    "фора 1", "кэф 1", "фора 2", "кэф 2", "статус",
]

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


# ----------------------------------------------------------------------------
# Скачивание страницы
# ----------------------------------------------------------------------------

def fetch_page(url, timeout=DEFAULT_TIMEOUT, retries=DEFAULT_RETRIES):
    """Скачивает HTML страницы. Возвращает текст или бросает RuntimeError."""
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru,en;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status != 200:
                    raise RuntimeError("HTTP {}".format(resp.status))
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return raw.decode("utf-8", errors="replace")
        except Exception as err:  # noqa: BLE001 - логируем любую ошибку сети
            last_err = err
            if attempt < retries:
                time.sleep(3 * attempt)
    raise RuntimeError("не удалось скачать страницу после {} попыток: {}".format(retries, last_err))


# ----------------------------------------------------------------------------
# Разбор страницы
# ----------------------------------------------------------------------------

def _attr(tag, name):
    m = re.search(name + r'="([^"]*)"', tag)
    return html.unescape(m.group(1)) if m else None


def parse_events(page_html):
    """Извлекает список матчей с форой из HTML страницы Marathonbet."""
    events = []
    # Каждый матч — блок <div class="bg coupon-row" data-event-...> ... </div>
    starts = [m.start() for m in re.finditer(r'<div class="bg coupon-row"', page_html)]
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(page_html)
        chunk = page_html[start:end]

        head = chunk[:chunk.find(">") + 1]  # только открывающий тег блока
        event_id = _attr(head, r"data-event-eventId")
        match_name = _attr(head, r"data-event-name")
        live = 'data-live="true"' in head

        if not event_id or not match_name:
            continue

        # Названия команд
        teams = re.findall(r'<span data-member-link="true">([^<]+)</span>', chunk)
        teams = [t.strip() for t in teams]
        team1 = teams[0] if len(teams) > 0 else ""
        team2 = teams[1] if len(teams) > 1 else ""

        # Время начала (первое вхождение в блоке)
        m_date = re.search(r'<div class="date-wrapper">\s*([^<]+?)\s*</div>', chunk)
        start_time = html.unescape(m_date.group(1)).strip() if m_date else ""

        # Ячейки форы: первая — Фора1, вторая — Фора2
        hcap_cells = re.findall(
            r'<td[^>]*data-market-type="HANDICAP"[^>]*>(.*?)</td>', chunk, re.S)
        f1 = k1 = f2 = k2 = None
        if len(hcap_cells) >= 1:
            f1, k1 = _line_price(hcap_cells[0])
        if len(hcap_cells) >= 2:
            f2, k2 = _line_price(hcap_cells[1])

        events.append({
            "id": event_id,
            "match": match_name,
            "team1": team1,
            "team2": team2,
            "start": start_time,
            "live": live,
            "f1": norm_line(f1),
            "k1": norm_price(k1),
            "f2": norm_line(f2),
            "k2": norm_price(k2),
        })
    return events


def _line_price(cell_html):
    """Из ячейки форы достаёт значение линии и коэффициент."""
    m_line = re.search(r'\(\s*([-+\d.]+)\s*\)', cell_html)
    m_price = re.search(r'data-selection-price="([\d.]+)"', cell_html)
    line = m_line.group(1) if m_line else None
    price = m_price.group(1) if m_price else None
    return line, price


def norm_line(value):
    """Нормализует линию: '-3.50' -> '-3.5', '3' -> '+3.0'; None -> None."""
    if value is None:
        return None
    try:
        v = float(value)
    except ValueError:
        return None
    return "{:+.1f}".format(v)


def norm_price(value):
    if value is None:
        return None
    try:
        return "{:.2f}".format(float(value))
    except ValueError:
        return None


# ----------------------------------------------------------------------------
# Хранение: state.json, history.csv, log.txt
# ----------------------------------------------------------------------------

def load_state(path):
    """Читает state.json; если файл повреждён (например, маркерами
    git-конфликта), восстанавливает последнюю хорошую версию из
    state.json.bak; если и её нет — начинает с чистого состояния."""
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception as err:  # noqa: BLE001 - любой мусор в JSON
            bak = path + ".bak"
            print("[!] state.json повреждён ({}): ".format(err), end="",
                  file=sys.stderr)
            if os.path.exists(bak):
                try:
                    with open(bak, encoding="utf-8") as f:
                        data = json.load(f)
                    print("восстановлено из резервной копии state.json.bak",
                          file=sys.stderr)
                    return data
                except Exception:  # noqa: BLE001 - копия тоже плохая
                    pass
            print("резервной копии нет — начинаю с чистого состояния",
                  file=sys.stderr)
    return {}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    # прежняя версия становится резервной копией (если она была валидной):
    # так повреждённый state.json не затирает последнюю хорошую копию
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                json.load(f)  # валидна ли прежняя версия?
            os.replace(path, path + ".bak")
        except Exception:  # noqa: BLE001 - битая прежняя версия не копия
            pass
    os.replace(tmp, path)


def append_csv(path, row):
    is_new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        if is_new:
            writer.writerow(CSV_COLUMNS)
        writer.writerow(row)


def append_log(path, text):
    with open(path, "a", encoding="utf-8") as f:
        f.write(text + "\n")


# ----------------------------------------------------------------------------
# Точное расписание: одна проверка на получасовой слот
# ----------------------------------------------------------------------------

def slot_start(dt, slot_minutes=CHECK_SLOT_MINUTES):
    """Начало получасового слота: 10:14:59 -> 10:00, 10:47 -> 10:30."""
    m = (dt.minute // slot_minutes) * slot_minutes
    return dt.replace(minute=m, second=0, microsecond=0)


def should_check_now(state_path, now=None):
    """True, если в текущем получасовом слоте линия ещё не проверялась.

    Метка времени последней проверки хранится в state.json (ключ last_check).
    Благодаря этому GitHub Actions может запускать скрипт хоть каждые 5 минут
    (его расписание срабатывает с задержками и иногда пропускает слоты) —
    фактическая проверка линии всё равно будет ровно одна на получасовку.
    """
    if now is None:
        now = datetime.now(MSK).replace(tzinfo=None)
    state = load_state(state_path)
    raw = state.get("last_check") if isinstance(state, dict) else None
    if not raw:
        return True
    try:
        last = datetime.strptime(str(raw), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return True  # испорченная метка — лучше проверить, чем пропустить
    return slot_start(last) < slot_start(now)


# ----------------------------------------------------------------------------
# Текстовый отчёт: динамика форы по каждой игре (report.txt)
# ----------------------------------------------------------------------------

MONTHS_RU = ["янв", "фев", "мар", "апр", "мая", "июн",
             "июл", "авг", "сен", "окт", "ноя", "дек"]


def _parse_check_dt(value):
    """'04.11.2026 23:57:35' -> datetime."""
    return datetime.strptime(value.strip(), "%d.%m.%Y %H:%M:%S")


def _fmt_check_dt(dt):
    """datetime -> '05 ноя 03:00'."""
    return "{:02d} {} {:02d}:{:02d}".format(
        dt.day, MONTHS_RU[dt.month - 1], dt.hour, dt.minute)


def _normalize_start(raw, check_dt):
    """Приводит время начала матча к datetime.

    На сайте два варианта: '05 ноя 03:00' (с датой) и просто '03:00'
    (когда матч в день проверки). Во втором случае дата берётся от даты
    проверки; если такое время раньше самой проверки — матч на следующий день.
    """
    raw = (raw or "").strip()
    if not raw:
        return None
    m = re.match(r"^(\d{1,2})\s+([а-яё]+)\.?\s+(\d{1,2}):(\d{2})$",
                 raw, re.IGNORECASE)
    if m:
        mon_name = m.group(2).lower()[:3]
        if mon_name not in MONTHS_RU:
            return None
        month = MONTHS_RU.index(mon_name) + 1
        year = check_dt.year
        if month == 1 and check_dt.month == 12:  # переход через новый год
            year += 1
        try:
            return datetime(year, month, int(m.group(1)),
                            int(m.group(3)), int(m.group(4)))
        except ValueError:
            return None
    m = re.match(r"^(\d{1,2}):(\d{2})$", raw)
    if m:
        start = check_dt.replace(hour=int(m.group(1)), minute=int(m.group(2)),
                                 second=0, microsecond=0)
        if start < check_dt - timedelta(minutes=5):
            start += timedelta(days=1)
        return start
    return None


def _report_pair(fora, price):
    """'фора (кэф)' с аккуратной заменой пустых значений на '—'."""
    fora = (fora or "").strip()
    price = (price or "").strip()
    if not fora and not price:
        return "—"
    return "{} ({})".format(fora or "—", price or "—")


# ----------------------------------------------------------------------------
# Оформление .txt-отчётов: разделители, шапки, колонки
# ----------------------------------------------------------------------------

RULE_WIDTH = 68      # ширина разделителей в .txt-отчётах
MARK_SHIFT = "🔴  "   # сдвиг форы: эмодзи (≈2 колонки) + 2 пробела = 4 колонки
MARK_PLAIN = "    "   # обычная строка: те же 4 колонки пробелами
MARK_SCORE = "✅  "   # итоговый счёт завершившегося матча
# Схлопывание «пустых» серий: если фора не менялась дольше этого срока,
# промежуточные проверки «без изменений» убираются из отчётов
# (остаётся последнее изменение и строка «··· далее N проверок …»)
STABLE_COMPRESS_AFTER = timedelta(hours=2)


def _rule(char="─"):
    """Горизонтальный разделитель .txt-отчёта."""
    return char * RULE_WIDTH


def _display_name(match_name):
    """Заголовок матча: 'Вашингтон Уизардс - Атланта Хокс' ->
    'ВАШИНГТОН УИЗАРДС – АТЛАНТА ХОКС' (для шапок блоков в отчётах)."""
    return (match_name or "").replace(" - ", " – ").upper()


def _line_body(line):
    """Линия проверки: '[фора 1 (кэф 1) / фора 2 (кэф 2)]'."""
    return "[{} / {}]".format(_report_pair(line["f1"], line["p1"]),
                              _report_pair(line["f2"], line["p2"]))


def _txt_line(line):
    """Строка проверки для .txt: '🔴  05 ноя 01:44   [+1.5 (1.83) / -1.5 (1.98)]'.

    Пометка 🔴 ставится в левом поле (эмодзи + 2 пробела ≈ те же 4 колонки,
    что и в обычной строке), поэтому времена всех строк выровнены."""
    prefix = MARK_SHIFT if line["changed"] else MARK_PLAIN
    return "{}{}   {}".format(prefix, _fmt_check_dt(line["chk"]),
                              _line_body(line))


def _checks_plural(n):
    """'5 проверок' / '3 проверки' / '1 проверка' для строк-многоточий."""
    if n % 10 == 1 and n % 100 != 11:
        return "{} проверка".format(n)
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "{} проверки".format(n)
    return "{} проверок".format(n)


def _matches_plural(n):
    """'5 матчей' / '3 матча' / '1 матч'."""
    if n % 10 == 1 and n % 100 != 11:
        return "{} матч".format(n)
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "{} матча".format(n)
    return "{} матчей".format(n)


def _squeeze_duplicates(run, prev_body):
    """Схлопывание подряд идущих проверок с той же самой линией.

    Повтор — проверка, у которой линия (фора И кэфы) в точности совпадает
    с предыдущей показанной строкой. Если подряд идут 2+ повтора (то есть
    3+ одинаковые строки с учётом показанной), они заменяются одной
    строкой-многоточием «ещё N проверок — линия та же (последняя …)».
    prev_body — линия предыдущей сохранённой строки (последний сдвиг или
    первая проверка): если первая проверка серии повторяет её, повторами
    считаются и они (сама показанная строка не дублируется).
    Одиночный повтор остаётся обычной строкой. Возвращает НОВЫЙ список.
    """
    out = []
    i, n = 0, len(run)
    while i < n:
        body = _line_body(run[i])
        j = i
        while j < n and _line_body(run[j]) == body:
            j += 1
        if body == prev_body:
            # вся группа — повторы уже показанной линии (в том числе 🔴);
            # одиночный повтор остаётся обычной строкой
            if j - i >= 2:
                out.append({"ellipsis": "ещё {} — линия та же (последняя {})".format(
                    _checks_plural(j - i), _fmt_check_dt(run[j - 1]["chk"]))})
            else:
                out.append(run[i])
        else:
            out.append(run[i])
            if j - i >= 3:
                out.append({"ellipsis": "ещё {} — линия та же (последняя {})".format(
                    _checks_plural(j - i - 1), _fmt_check_dt(run[j - 1]["chk"]))})
            else:
                out.extend(run[i + 1:j])  # одиночный повтор — обычной строкой
        prev_body = body
        i = j
    return out


def _compress_lines(lines):
    """Схлопывает повторы одинаковых линий и длинные серии «без изменений».

    Два правила:
    1) Подряд идущие проверки с ОДИНАКОВОЙ линией (фора и кэфы те же):
       при 3+ одинаковых строках подряд остаётся первая, остальные
       заменяются многоточием «ещё N проверок — линия та же (последняя …)».
       Первая проверка матча и сдвиг (🔴) всегда остаются как есть.
    2) Серия проверок без сдвига форы, длящаяся 2 часа и больше
       (STABLE_COMPRESS_AFTER, 2+ проверки), целиком заменяется одной
       строкой «далее N проверок без изменений (последняя …)» — даже если
       кэфы внутри двигались.
    Серии короче 2 часов показываются по правилу 1. Возвращает НОВЫЙ список.
    """
    if len(lines) <= 1:
        return list(lines)
    out = [lines[0]]  # первая проверка (появление в линии) — всегда
    prev_body = _line_body(lines[0])
    i, n = 1, len(lines)
    while i < n:
        if lines[i]["changed"]:
            out.append(lines[i])
            prev_body = _line_body(lines[i])
            i += 1
            continue
        j = i
        while j < n and not lines[j]["changed"]:
            j += 1
        run = lines[i:j]  # максимальная серия подряд «без изменений»
        anchor = out[-1]["chk"]  # последний сдвиг или первая проверка
        if (len(run) >= 2
                and run[-1]["chk"] - anchor >= STABLE_COMPRESS_AFTER):
            out.append({"ellipsis": "далее {} без изменений (последняя {})".format(
                _checks_plural(len(run)), _fmt_check_dt(run[-1]["chk"]))})
        else:
            out.extend(_squeeze_duplicates(run, prev_body))
        prev_body = _line_body(run[-1])
        i = j
    return out


def _txt_block_lines(lines):
    """Строки блока матча для .txt: со схлопыванием длинных серий."""
    out = []
    for l in _compress_lines(lines):
        if "ellipsis" in l:
            out.append("    ··· " + l["ellipsis"] + " ···")
        else:
            out.append(_txt_line(l))
    return out


def _match_head_txt(num, block):
    """Шапка блока матча для .txt-отчётов (время начала — московское)."""
    start_txt = (_fmt_check_dt(block["start"].replace(second=0, microsecond=0))
                 if block["start"] else "—")
    return [
        _rule(),
        "{}. {}".format(num, _display_name(block["name"])),
        "   начало {} · проверок: {} · сдвигов форы: {}".format(
            start_txt, len(block["lines"]), block["shifts"]),
    ]


_HTML_STYLE = (
    "<style>"
    "body{font-family:-apple-system,'Segoe UI',Roboto,Arial,sans-serif;"
    "margin:14px;color:#1a1a1a;}"
    "h1{font-size:18px;margin:0 0 4px;}"
    ".meta{color:#666;font-size:13px;margin-bottom:8px;line-height:1.5;}"
    ".legend{font-size:12.5px;color:#444;margin:10px 0 16px;}"
    ".legend .sw{display:inline-block;width:12px;height:12px;"
    "background:#fdecea;border:1px solid #d32f2f;vertical-align:-1px;"
    "margin-right:6px;}"
    ".match{margin-bottom:14px;}"
    ".game-head{font-weight:600;margin:14px 0 4px;font-size:14px;}"
    ".line{font-family:Consolas,'Courier New',monospace;font-size:13.5px;"
    "padding:3px 8px;}"
    ".changed{background:#fdecea;color:#b71c1c;font-weight:600;"
    "border-left:3px solid #d32f2f;}"
    ".final{font-family:Consolas,'Courier New',monospace;font-size:13.5px;"
    "padding:3px 8px;color:#1b5e20;font-weight:600;"
    "border-left:3px solid #2e7d32;margin-top:2px;}"
    ".hidden{color:#8a8a8a;font-size:12.5px;font-style:italic;padding:2px 8px;}"
    "</style>"
)


def _write_html(html_path, title, body_lines):
    """Сохраняет HTML-страницу (utf-8) атомарно."""
    out = [
        "<!DOCTYPE html>",
        '<html lang="ru">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>{}</title>".format(html.escape(title, quote=False)),
        _HTML_STYLE,
        "</head>",
        "<body>",
    ] + list(body_lines) + ["</body>", "</html>"]
    tmp = html_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, html_path)


def _load_history_matches(csv_path):
    """Читает history.csv и группирует записи по матчам.

    Возвращает словарь {id: {"name", "start_dated", "start_plain",
    "first_check", "rows": [(время_проверки, строка_csv), ...]}}.
    """
    matches = {}
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter=";"):
            try:
                chk = _parse_check_dt(row.get("время проверки") or "")
            except ValueError:
                continue
            mid = (row.get("id матча") or row.get("матч") or "").strip()
            m = matches.setdefault(mid, {
                "name": (row.get("матч") or "").strip(),
                "start_dated": None,   # начало из записи с датой '05 ноя 03:00'
                "start_plain": None,   # начало из записи только со временем
                "first_check": chk,
                "rows": [],
            })
            m["rows"].append((chk, row))
            if chk < m["first_check"]:
                m["first_check"] = chk

            raw_start = (row.get("начало (МСК)") or "").strip()
            norm = _normalize_start(raw_start, chk)
            if norm is None:
                continue
            if re.search(r"[а-яё]", raw_start, re.IGNORECASE):
                if m["start_dated"] is None or norm < m["start_dated"]:
                    m["start_dated"] = norm
            elif m["start_plain"] is None or norm < m["start_plain"]:
                m["start_plain"] = norm
    return matches


def _match_blocks(matches):
    """Собирает блоки отчёта по матчам (сортировка по времени начала).

    Возвращает список словарей:
      {"name": str, "start": datetime|None,
       "lines": [словарь проверки: chk, f1, p1, f2, p2, changed],
       "shifts": int}
    Сдвигом считается изменение форы относительно ПРЕДЫДУЩЕЙ проверки
    (движение кэфов изменением не считается). Проверки после начала
    матча не включаются.
    """
    def sort_key(mid):
        m = matches[mid]
        start = m["start_dated"] or m["start_plain"]
        return (start or datetime.max, m["name"])

    blocks = []
    for mid in sorted(matches, key=sort_key):
        m = matches[mid]
        start = m["start_dated"] or m["start_plain"]
        rows = sorted(m["rows"], key=lambda x: x[0])
        if start is not None:
            before = [r for r in rows if r[0] <= start]
            if before:  # проверки после начала матча не показываем
                rows = before
        lines = []
        prev_fora = None
        for chk, row in rows:
            f1 = (row.get("фора 1") or "").strip()
            f2 = (row.get("фора 2") or "").strip()
            lines.append({
                "chk": chk,
                "f1": f1, "p1": (row.get("кэф 1") or "").strip(),
                "f2": f2, "p2": (row.get("кэф 2") or "").strip(),
                "changed": prev_fora is not None and (f1, f2) != prev_fora,
            })
            prev_fora = (f1, f2)
        blocks.append({
            "mid": mid,
            "name": m["name"],
            "start": start,
            "first": m["first_check"],
            "lines": lines,
            "shifts": sum(1 for l in lines if l["changed"]),
        })
    return blocks


def _write_line_report_html(blocks, html_path, generated_at):
    """HTML-версия общего отчёта: строки со сдвигом форы — красные целиком."""
    upd = (generated_at or datetime.now(MSK)).strftime("%d.%m.%Y %H:%M МСК")
    body = [
        "<h1>Динамика форы NBA — Marathonbet</h1>",
        '<div class="meta">Время проверок московское. Обновлён: {}.<br>'
        "По каждой игре: все проверки от появления в линии до начала матча.<br>"
        "Формат: [фора 1 (кэф 1) / фора 2 (кэф 2)].</div>".format(upd),
        '<div class="legend"><span class="sw"></span>красная строка — фора '
        "изменилась по сравнению с предыдущей проверкой (движение кэфов "
        "изменением не считается)</div>",
    ]
    for i, block in enumerate(blocks, 1):
        start_txt = (_fmt_check_dt(block["start"].replace(second=0, microsecond=0))
                     if block["start"] else "—")
        body.append('<div class="match">')
        body.append('<div class="game-head">{}</div>'.format(html.escape(
            "{}. {} · начало {} · проверок: {} · сдвигов форы: {}".format(
                i, _display_name(block["name"]), start_txt,
                len(block["lines"]), block["shifts"]), quote=False)))
        for line in _compress_lines(block["lines"]):
            if "ellipsis" in line:
                body.append('<div class="hidden">··· {} ···</div>'.format(
                    html.escape(line["ellipsis"], quote=False)))
                continue
            cls = "line changed" if line["changed"] else "line"
            body.append('<div class="{}">{}</div>'.format(
                cls, html.escape("{}   {}".format(
                    _fmt_check_dt(line["chk"]), _line_body(line)),
                    quote=False)))
        body.append("</div>")
    _write_html(html_path, "Динамика форы NBA — Marathonbet", body)


def build_line_report(csv_path, report_path, html_path=None, generated_at=None):
    """Строит текстовый отчёт по истории проверок (history.csv).

    По каждой игре — все её проверки от первого появления в линии
    до начала матча. Строки, где фора сдвинулась относительно предыдущей
    проверки, помечаются 🔴 (в txt) и выделяются красной строкой (в html,
    если задан html_path). Возвращает количество матчей, попавших в отчёт.
    """
    blocks = _match_blocks(_load_history_matches(csv_path))
    upd = (generated_at or datetime.now(MSK)).strftime("%d.%m.%Y %H:%M МСК")

    lines = [
        _rule("━"),
        "  NBA · ДИНАМИКА ФОРЫ — MARATHONBET",
        "  Обновлён: {} · время проверок московское".format(upd),
        _rule("━"),
        "  По каждой игре: все проверки от появления в линии до начала матча.",
        "  Формат линии: [фора 1 (кэф 1) / фора 2 (кэф 2)].",
        "  🔴 — фора сдвинулась относительно предыдущей проверки",
        "     (движение кэфов изменением не считается).",
    ]
    for i, block in enumerate(blocks, 1):
        lines.extend(_match_head_txt(i, block))
        lines.extend(_txt_block_lines(block["lines"]))

    tmp = report_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, report_path)

    if html_path:
        _write_line_report_html(blocks, html_path, generated_at)
    return len(blocks)


def _split_team_names(match_name):
    """'Вашингтон Уизардс - Атланта Хокс' -> ('Вашингтон Уизардс', 'Атланта Хокс').
    Разделитель — ' - ' (с пробелами); названия команд дефис без пробелов
    ('Лос-Анджелес Клипперс') не разрезают."""
    parts = match_name.split(" - ")
    if len(parts) != 2:
        return None
    return parts[0].strip(), parts[1].strip()


def _match_abbrs(match_name):
    """Пара аббревиатур ESPN для матча или None, если команда не распознана."""
    names = _split_team_names(match_name or "")
    if names is None:
        return None
    try:
        return TEAM_ABBR[names[0]], TEAM_ABBR[names[1]]
    except KeyError:
        return None


def _load_results(path):
    """Читает кэш итоговых счётов data/results.json.

    Формат: {id матча: {"score": "126:115"|None, "ot": bool, "tries": int}}
    """
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_results(path, results):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _fetch_espn_scoreboard(date, timeout=DEFAULT_TIMEOUT):
    """Итоги NBA за дату (дата по восточно-американскому времени).

    Возвращает словарь {frozenset({abbr1, abbr2}): {"scores": {abbr: очки},
    "ot": bool}} по ЗАВЕРШЁННЫМ матчам этого дня.
    """
    url = ESPN_SCOREBOARD.format(date=date.strftime("%Y%m%d"))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    out = {}
    for ev in data.get("events", []):
        try:
            comp = ev["competitions"][0]
            status = ev["status"]
            if not status.get("type", {}).get("completed"):
                continue
            abbrs, scores = set(), {}
            for c in comp["competitors"]:
                raw = (c.get("team") or {}).get("abbreviation", "").upper()
                abbr = ESPN_ABBR_ALIAS.get(raw, raw)
                abbrs.add(abbr)
                try:
                    scores[abbr] = int(c.get("score"))
                except (TypeError, ValueError):
                    scores[abbr] = None
            if len(abbrs) != 2 or any(v is None for v in scores.values()):
                continue
            ot = status.get("period", 4) >= 5 or "OT" in (
                status.get("type", {}).get("description") or "")
            out[frozenset(abbrs)] = ({"scores": scores, "ot": ot})
        except (KeyError, IndexError, TypeError):
            continue
    return out


def fetch_final_scores(csv_path, results_path, timeout=DEFAULT_TIMEOUT):
    """Дополняет кэш results.json итоговыми счётами завершившихся матчей.

    Матч считается завершённым, если прошло >= 2.5 ч с начала; счёт ищется
    в результатах NBA за соответствующий день (по времени США, с запасным
    предыдущим днём). Счёт записывается в порядке команд Marathonbet:
    "итоговый счёт X:Y" — X очков первой команды в названии матча.
    Возвращает число вновь найденных счётов.
    """
    matches = _load_history_matches(csv_path)
    results = _load_results(results_path)
    # история хранит наивное московское время — сравним с наивным "сейчас" МСК
    now = datetime.now(MSK).replace(tzinfo=None)

    pending = []  # (id, матч, начало)
    for mid, m in matches.items():
        start = m["start_dated"] or m["start_plain"]
        if start is None or now < start + GAME_OVER_AFTER:
            continue  # ещё не должен был закончиться
        rec = results.get(mid) or {}
        if rec.get("score"):
            continue  # счёт уже известен
        if rec.get("tries", 0) >= SCORE_MAX_TRIES:
            continue  # так и не нашли — больше не ищем
        if _match_abbrs(m["name"]) is None:
            continue  # неизвестное название команды
        pending.append((mid, m["name"], start))
    if not pending:
        return 0

    # у NBA матч начинается 12:00-22:59 по Востоку (ET = МСК - 8 ч);
    # для подстраховки ищем и за предыдущую дату
    dates = set()
    for _, _, start in pending:
        et = start - timedelta(hours=8)
        dates.add(et.date())
        dates.add(et.date() - timedelta(days=1))

    boards = {}
    for d in sorted(dates):
        try:
            boards[d] = _fetch_espn_scoreboard(d, timeout=timeout)
        except Exception as err:  # noqa: BLE001 - сеть/сайт: попробуем в следующий раз
            print("[!] ESPN {}: {}".format(d.strftime("%d.%m.%Y"), err),
                  file=sys.stderr)
            boards[d] = {}

    found = 0
    for mid, name, start in pending:
        abbrs = _match_abbrs(name)
        key = frozenset(abbrs)
        rec = results.setdefault(mid, {"score": None, "ot": False, "tries": 0})
        rec["tries"] = rec.get("tries", 0) + 1
        et = start - timedelta(hours=8)
        hit = None
        for d in (et.date(), et.date() - timedelta(days=1)):
            if key in boards.get(d, {}):
                hit = boards[d][key]
                break
        if hit is not None:
            # счёт в порядке команд из названия матча (первая:вторая)
            sc = hit["scores"]
            rec["score"] = "{}:{}".format(sc[abbrs[0]], sc[abbrs[1]])
            rec["ot"] = bool(hit.get("ot"))
            found += 1
    _save_results(results_path, results)
    return found


def build_changes_archive(csv_path, out_dir, generated_at=None, results_path=None):
    """Архив изменений по игровым дням (только .txt, без .html).

    Для каждого игрового дня (дата начала матчей по МСК), в котором хотя бы
    у одной игры сдвинулась фора, создаёт в папке out_dir файл ГГГГ-ММ-ДД.txt.
    Внутри — только игры со сдвигами, все их проверки от появления в линии
    до начала матча; строки со сдвигом помечены 🔴; после завершения
    матча в конце его блока добавляется строка «Итоговый счёт: X:Y»
    (с пометкой об овертайме, если он был) из кэша results.json.
    Старые .html из папки удаляются (версии до 06.11.2026 создавали их).
    Возвращает список созданных файлов.
    """
    blocks = _match_blocks(_load_history_matches(csv_path))
    results = _load_results(results_path)

    days = {}  # дата начала матчей -> список блоков
    for block in blocks:
        if block["shifts"] <= 0 or block["start"] is None:
            continue
        days.setdefault(block["start"].date(), []).append(block)

    os.makedirs(out_dir, exist_ok=True)
    written = []
    for day in sorted(days):
        day_blocks = days[day]
        txt_path = os.path.join(out_dir, day.strftime("%Y-%m-%d") + ".txt")
        _write_day_txt(day, day_blocks, txt_path, results, generated_at)
        written.append(txt_path)
    # убираем .html прошлых версий — в архиве теперь только .txt
    for fn in os.listdir(out_dir):
        if fn.endswith(".html"):
            try:
                os.remove(os.path.join(out_dir, fn))
            except OSError:
                pass
    return written


def _day_head_txt(day, day_blocks, generated_at=None, all_games=False):
    """Шапка дневного файла (общая для архива изменений и полных отчётов)."""
    total_shifts = sum(b["shifts"] for b in day_blocks)
    with_shifts = sum(1 for b in day_blocks if b["shifts"])
    upd = (generated_at or datetime.now(MSK)).strftime("%d.%m.%Y %H:%M МСК")
    title = "ИГРОВОЙ ДЕНЬ {} (МСК) — {}".format(
        day.strftime("%d.%m.%Y"),
        "ВСЕ ИГРЫ ДНЯ" if all_games else "ИГРЫ СО СДВИГАМИ ФОРЫ")
    if all_games:
        stats = "Игр: {} · со сдвигами форы: {} · сдвигов: {}".format(
            len(day_blocks), with_shifts, total_shifts)
        notes = [
            "  По каждой игре: все проверки от появления в линии до закрытия",
            "  (последняя проверка перед началом матча).",
            "  Формат линии: [фора 1 (кэф 1) / фора 2 (кэф 2)] · 🔴 — сдвиг форы.",
        ]
    else:
        stats = "Игр со сдвигами: {} · сдвигов форы: {}".format(
            len(day_blocks), total_shifts)
        notes = [
            "  По каждой игре: все проверки от появления в линии до начала матча.",
            "  🔴 — сдвиг форы · ✅ — итоговый счёт завершившегося матча.",
        ]
    return [
        _rule("━"),
        "  " + title,
        "  {} · обновлён: {}".format(stats, upd),
        _rule("━"),
    ] + notes


def _final_lines(block, results):
    """Строка (или пустой список) с итоговым счётом после блока матча.

    Счёт известен, если матч завершился и итог найден в кэше results.json
    (results передаются как {id матча: {...}}).
    """
    rec = (results or {}).get(block.get("mid")) or {}
    score = rec.get("score")
    if not score:
        return []
    line = MARK_SCORE + "Итоговый счёт: {}".format(score)
    if rec.get("ot"):
        line += " (овертайм)"
    return [line]


def _write_day_txt(day, day_blocks, txt_path, results=None, generated_at=None):
    """Файл архива изменений за игровой день (только .txt)."""
    lines = _day_head_txt(day, day_blocks, generated_at, all_games=False)
    for i, block in enumerate(day_blocks, 1):
        lines.extend(_match_head_txt(i, block))
        lines.extend(_txt_block_lines(block["lines"]))
        lines.extend(_final_lines(block, results))
    tmp = txt_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, txt_path)


def _day_of(block):
    """Игровой день блока: дата начала матча (или первой проверки, если
    время начала в истории так и не появилось)."""
    return block["start"].date() if block["start"] else block["first"].date()


def _day_file_name(day):
    """Имя дневного файла отчёта: 5.11.txt, 6.11.txt (без ведущих нулей)."""
    return "{}.{}.txt".format(day.day, day.month)


def build_day_reports(csv_path, out_dir, generated_at=None):
    """Полные отчёты по игровым дням: out_dir/Д.М.txt (5.11.txt, 6.11.txt…).

    За каждый игровой день (дата начала матчей по МСК) создаёт файл,
    где собраны ВСЕ игры этого дня и все их проверки от первого появления
    в линии до закрытия линии (последней проверки перед началом матча).
    Проверки после начала матча не включаются; строки со сдвигом форы
    помечены 🔴. Пересобирается целиком после каждой проверки.
    Возвращает список созданных файлов.
    """
    blocks = _match_blocks(_load_history_matches(csv_path))

    days = {}  # дата игрового дня -> список блоков (отсортированы по началу)
    for block in blocks:
        days.setdefault(_day_of(block), []).append(block)

    os.makedirs(out_dir, exist_ok=True)
    wanted = set()
    written = []
    for day in sorted(days):
        path = os.path.join(out_dir, _day_file_name(day))
        _write_gameday_txt(day, days[day], path, generated_at)
        written.append(path)
        wanted.add(os.path.basename(path))
    # дневные файлы прошлых запусков, которых больше нет в истории,
    # удаляем — чтобы в папке остались только актуальные дни
    for fn in os.listdir(out_dir):
        if fn.endswith(".txt") and fn not in wanted:
            os.remove(os.path.join(out_dir, fn))
    return written


def _write_gameday_txt(day, day_blocks, txt_path, generated_at=None):
    """Файл полного отчёта за игровой день (все игры) — только .txt."""
    lines = _day_head_txt(day, day_blocks, generated_at, all_games=True)
    for i, block in enumerate(day_blocks, 1):
        lines.extend(_match_head_txt(i, block))
        lines.extend(_txt_block_lines(block["lines"]))
    tmp = txt_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, txt_path)


def _write_day_html(day, day_blocks, html_path, results=None):
    # HTML-версии архива изменений больше не создаются (только .txt);
    # функция оставлена пустой для совместимости старых вызовов.
    return None


# ----------------------------------------------------------------------------
# Читаемый журнал log.txt: пересборка из history.csv со схлопыванием
# ----------------------------------------------------------------------------

def _log_detail(row, prev_fora):
    """Описание линии одного матча для строки журнала log.txt.

    row — запись history.csv текущей проверки; prev_fora — (фора1, фора2)
    той же игры из предыдущей проверки (или None). Формат совпадает с тем,
    что скрипт писал в журнал напрямую: 'фора Команда 1: -9.5 (1.93), ...',
    при сдвиге форы — 'было [...] → стало [...]; фора 1: X → Y'.
    """
    def val(raw):
        raw = (raw or "").strip()
        return raw if raw else None

    f1, f2 = val(row.get("фора 1")), val(row.get("фора 2"))
    k1, k2 = val(row.get("кэф 1")), val(row.get("кэф 2"))
    status = (row.get("статус") or "").strip()
    teams = _split_team_names((row.get("матч") or "").strip()) \
        or ("команда 1", "команда 2")
    t1, t2 = teams

    def pair(fora, kef):
        return "{} ({})".format(fora if fora is not None else "—",
                                kef if kef is not None else "—")

    if f1 is None and f2 is None:
        return "фора не выставлена"
    if status == "ИЗМЕНЕНИЕ" and prev_fora is not None:
        diffs = []
        if (f1 or None) != (prev_fora[0] or None):
            diffs.append("фора 1: {} → {}".format(
                prev_fora[0] or "—", f1 or "—"))
        if (f2 or None) != (prev_fora[1] or None):
            diffs.append("фора 2: {} → {}".format(
                prev_fora[1] or "—", f2 or "—"))
        if diffs:  # форы действительно сдвинулись
            return "было [{}/{}] → стало [{}/{}]; {}".format(
                prev_fora[0] or "—", prev_fora[1] or "—",
                f1 or "—", f2 or "—", "; ".join(diffs))
        # статус «ИЗМЕНЕНИЕ», но форы те же (двигались только кэфы —
        # так писали ранние версии) — показываем просто текущую линию
    return "фора {}: {}, {}: {}".format(
        t1, pair(f1, k1), t2, pair(f2, k2))


def _log_check_lines(rows, last_fora, only_new=False):
    """Строки одной проверки для журнала log.txt.

    rows — записи history.csv этой проверки (в порядке страницы);
    last_fora — словарь {id матча: (фора1, фора2)} с состоянием ПОСЛЕДНЕЙ
    проверки, обновляется по ВСЕМ строкам (даже пропущенным — иначе
    сломается контекст «было → стало»); only_new=True выводит только новые
    матчи и сдвиги форы. Возвращает список строк.
    """
    lines = []
    for row in rows:
        mid = (row.get("id матча") or row.get("матч") or "").strip()
        status = (row.get("статус") or "").strip()
        if not only_new or status != "БЕЗ ИЗМЕНЕНИЙ":
            lines.append("{} | {}: {}".format(
                (row.get("начало (МСК)") or "—").strip(),
                (row.get("матч") or "—").strip(),
                _log_detail(row, last_fora.get(mid))))
        last_fora[mid] = ((row.get("фора 1") or "").strip(),
                          (row.get("фора 2") or "").strip())
    return lines


def build_log_txt(csv_path, log_path, keep_errors=20):
    """Пересобирает журнал log.txt из history.csv как журнал изменений.

    В каждой проверке выводятся ТОЛЬКО новые матчи и сдвиги форы
    («было → стало»); если остальные матчи не двигались — в конце блока
    строка «··· остальные N матчей: без изменений ···». Проверки, в которых
    не сдвинулась ни одна фора, подряд идущие длиной 2 часа и больше
    (STABLE_COMPRESS_AFTER), заменяются одной строкой «··· далее N проверок
    без изменений (…) ···»; серии короче — краткими блоками «··· без
    изменений ···». Строки ошибок связи ([!] …) из старого журнала
    сохраняются в конце файла (последние keep_errors).
    """
    checks = {}  # время проверки -> [записи csv]
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter=";"):
            try:
                chk = _parse_check_dt(row.get("время проверки") or "")
            except ValueError:
                continue
            checks.setdefault(chk, []).append(row)

    chks = sorted(checks)
    interesting = {
        chk: any((r.get("статус") or "").strip() != "БЕЗ ИЗМЕНЕНИЙ"
                 for r in checks[chk])
        for chk in chks
    }

    out = ["Журнал проверок линии NBA (Marathonbet) — московское время.",
           "В проверках показаны только новые матчи и сдвиги форы; серии",
           "проверок «без изменений» дольше 2 часов схлопнуты в строки «···».",
           ""]

    def block(chk):
        """Заголовок + строки одной проверки (только новое и сдвиги)."""
        rows = checks[chk]
        new_n = sum(1 for r in rows
                    if (r.get("статус") or "").strip() == "НОВЫЙ МАТЧ")
        chg_n = sum(1 for r in rows
                    if (r.get("статус") or "").strip() == "ИЗМЕНЕНИЕ")
        head = "=== {} МСК | матчей: {}".format(
            chk.strftime("%d.%m.%Y %H:%M:%S"), len(rows))
        if new_n:
            head += ", новых: {}".format(new_n)
        if chg_n:
            head += ", сдвигов: {}".format(chg_n)
        lines = [head + " ==="]
        lines.extend(_log_check_lines(rows, last_fora, only_new=True))
        same_n = len(rows) - new_n - chg_n
        if same_n > 0:
            lines.append("··· остальные {} без изменений ···".format(
                _matches_plural(same_n)))
        return lines

    last_fora = {}  # id матча -> (фора1, фора2) после последней проверки
    i, n = 0, len(chks)
    while i < n:
        if interesting[chks[i]]:
            out.extend(block(chks[i]))
            out.append("")
            i += 1
            continue
        j = i
        while j < n and not interesting[chks[j]]:
            j += 1
        run = chks[i:j]
        if len(run) >= 2 and run[-1] - run[0] >= STABLE_COMPRESS_AFTER:
            out.append("··· далее {} без изменений ({} → {}) ···".format(
                _checks_plural(len(run)),
                _fmt_check_dt(run[0]), _fmt_check_dt(run[-1])))
        else:
            for chk in run:
                out.append("=== {} МСК | матчей: {} ===".format(
                    chk.strftime("%d.%m.%Y %H:%M:%S"), len(checks[chk])))
                out.append("··· без изменений ···")
            out.append("")
        i = j

    # строки ошибок связи из старого журнала сохраняем в конце
    errors = []
    if os.path.exists(log_path):
        try:
            with open(log_path, encoding="utf-8", errors="replace") as f:
                errors = [ln.rstrip("\n") for ln in f if ln.startswith("[!]")]
        except OSError:
            errors = []
    if errors:
        out.append("=== последние ошибки связи ===")
        out.extend(errors[-keep_errors:])

    tmp = log_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, log_path)


# ----------------------------------------------------------------------------
# Один цикл проверки
# ----------------------------------------------------------------------------

def snapshot_tuple(ev):
    return (ev["f1"], ev["k1"], ev["f2"], ev["k2"])


def fmt_fora(ev):
    """Красивое описание текущей линии для лога."""
    if ev["f1"] is None and ev["f2"] is None:
        return "фора не выставлена"
    parts = []
    name1 = ev["team1"] or "команда 1"
    name2 = ev["team2"] or "команда 2"
    parts.append("{}: {} ({})".format(
        name1, ev["f1"] if ev["f1"] is not None else "—",
        ev["k1"] if ev["k1"] is not None else "—"))
    parts.append("{}: {} ({})".format(
        name2, ev["f2"] if ev["f2"] is not None else "—",
        ev["k2"] if ev["k2"] is not None else "—"))
    return "фора " + ", ".join(parts)


def fmt_changes(prev, ev):
    """Перечисляет сдвиги ФОРЫ по сравнению с прошлым снимком (кэфы не считаем)."""
    labels = [
        ("фора 1", 0),
        ("фора 2", 2),
    ]
    diffs = []
    for label, idx in labels:
        cur_val = snapshot_tuple(ev)[idx]
        old_val = prev[idx]
        if cur_val != old_val:
            diffs.append("{}: {} → {}".format(label, old_val if old_val else "—",
                                              cur_val if cur_val else "—"))
    return "; ".join(diffs)


# ----------------------------------------------------------------------------
# Telegram: уведомления о переходе форы через ноль (минус -> плюс)
# ----------------------------------------------------------------------------

# Включается, если заданы обе переменные окружения: TG_TOKEN (токен бота
# от @BotFather) и TG_CHAT (ID канала, вида -100…). На GitHub они берутся
# из секретов репозитория (см. monitor.yml). Без них монитор работает
# как раньше — только без уведомлений.
TG_ENV_TOKEN = "TG_TOKEN"
TG_ENV_CHAT = "TG_CHAT"

# Дневная сводка «фора минус -> плюс»: полные карточки игр за игровой день
TG_DAILY_HOUR_DEFAULT = 10   # час (МСК), раньше которого сводка не шлётся
TG_DAILY_SCORE_WAIT = timedelta(hours=12)  # сколько ждать итоговые счёты
TG_DAILY_BACKLOG_DAYS = 1    # при первом включении дни старше этого не шлются
TG_MSG_LIMIT = 4096          # лимит одного сообщения Telegram
MARK_FLIP = "🔄  "            # переход форы через ноль (минус -> плюс)

# Напоминание за N минут до начала матча, в котором фора 1 проходила
# через ноль «минус -> плюс» (шлётся в тот же чат, сайт не нужен)
TG_FLIP_REMIND_BEFORE_DEFAULT = 30   # минут до начала (TG_FLIP_REMIND_BEFORE)
TG_FLIP_REMIND_KEEP_DAYS = 2         # сколько дней хранить записи в state.json


def _fora_float(value):
    """'-3.5' -> -3.5; None, пустая строка или мусор -> None."""
    if value is None:
        return None
    try:
        return float(str(value).replace(",", "."))
    except ValueError:
        return None


def detect_minus_to_plus(prev, ev):
    """Фора 1 прошла с МИНУСА на ПЛЮС по сравнению с прошлым снимком?

    prev — снимок из state.json [фора1, кэф1, фора2, кэф2, (время)];
    ev — текущее событие. Считается только пересечение нуля: фора была
    отрицательной (например −1.5), стала положительной (например +1.5).
    Обычные сдвиги (−3.5 → −2.5) и обратный флип (+ → −) не считаются.
    """
    old = None
    if isinstance(prev, (list, tuple)) and len(prev) >= 1:
        old = _fora_float(prev[0])
    new = _fora_float(ev.get("f1"))
    return old is not None and new is not None and old < 0 < new


def send_telegram(token, chat_id, text, timeout=15):
    """Отправка сообщения в Telegram (sendMessage, HTML).

    Возвращает (True, None) при успехе или (False, описание ошибки).
    """
    url = "https://api.telegram.org/bot{}/sendMessage".format(token)
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload,
        headers={"Content-Type": "application/json",
                 "User-Agent": "fora-monitor"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("ok"):
            return True, None
        return False, "Telegram API: {}".format(
            data.get("description", "неизвестная ошибка"))
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:200]
        except Exception:  # noqa: BLE001 - тело ошибки не критично
            pass
        return False, "HTTP {}: {} {}".format(exc.code, exc.reason, body)
    except Exception as err:  # noqa: BLE001 - сеть/таймаут
        return False, str(err)


def build_flip_message(flips, ts):
    """Текст Telegram-сообщения о переходах форы «минус -> плюс» (HTML).

    flips — список словарей {match, start, live, prev, cur}; ts — время
    текущей проверки («25.11.2026 23:30:05»). Названия команд экранируются.
    """
    head = "🔄 Фора прошла через ноль (минус → плюс)"
    if len(flips) > 1:
        head += " — матчей: {}".format(len(flips))
    blocks = []
    for f in flips:
        p, c = f["prev"], f["cur"]
        prev_ts = p[4] if len(p) >= 5 and p[4] else None
        was = "Было{}: [{} ({}) / {} ({})]".format(
            " ({})".format(prev_ts[:16]) if prev_ts else "",
            p[0] or "—", p[1] or "—", p[2] or "—", p[3] or "—")
        became = "Стало ({} МСК): [{} ({}) / {} ({})]".format(
            ts[:16], c[0] or "—", c[1] or "—", c[2] or "—", c[3] or "—")
        blocks.append("\n".join([
            "🏀 " + html.escape(f["match"] or "матч"),
            "Начало: {}{}".format(
                f["start"] or "—", " · LIVE" if f["live"] else " МСК"),
            was,
            became,
        ]))
    joiner = "\n\n────────────\n\n" if len(flips) > 1 else "\n\n"
    return head + "\n\n" + joiner.join(blocks)


def _tg_flip_logline(flip, ts):
    """Строка журнала tg_log.txt по одному переходу."""
    return "{} | {} | фора 1: {} → {}".format(
        ts, flip["match"], flip["prev"][0] if flip["prev"] else "—",
        flip["cur"][0] if flip["cur"] else "—")


def append_tg_log(path, line):
    """Строка в журнал отправок Telegram (data/tg_log.txt)."""
    try:
        if not os.path.exists(path):
            with open(path, "a", encoding="utf-8") as f:
                f.write("# Журнал отправок Telegram: переходы форы «минус → плюс»\n")
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as err:
        print("[!] не удалось записать tg_log.txt: {}".format(err), file=sys.stderr)


# ----------------------------------------------------------------------------
# Telegram: дневная сводка «фора минус -> плюс» (полные карточки за день)
# ----------------------------------------------------------------------------

def _daily_hour():
    """Час отправки дневной сводки (МСК): TG_DAILY_HOUR или 10 по умолчанию."""
    raw = os.environ.get("TG_DAILY_HOUR", "").strip()
    if not raw:
        return TG_DAILY_HOUR_DEFAULT
    try:
        hour = int(raw)
    except ValueError:
        hour = -1
    if 0 <= hour <= 23:
        return hour
    print("[!] TG_DAILY_HOUR={!r} не понят (нужно целое 0–23) — использую {}".format(
        raw, TG_DAILY_HOUR_DEFAULT), file=sys.stderr)
    return TG_DAILY_HOUR_DEFAULT


def _daily_enabled():
    """Включена ли дневная сводка: переменная TG_DAILY=0 её отключает."""
    return os.environ.get("TG_DAILY", "").strip().lower() not in (
        "0", "false", "no", "off")


def _flip_crossings(block):
    """Индексы проверок блока, где фора 1 прошла с МИНУСА на ПЛЮС.

    Возвращает список индексов строк block["lines"]: линия i — переход,
    если предыдущая известная фора 1 была отрицательной, а текущая
    положительная (проверки без линии пропускаются, последняя известная
    фора сохраняется). Обычные сдвиги (−3.5 → −2.5) и обратный переход
    (+ → −) не считаются — так же, как в detect_minus_to_plus.
    """
    out = []
    prev = None
    for i, line in enumerate(block["lines"]):
        v = _fora_float(line["f1"])
        if v is None:
            continue
        if prev is not None and prev < 0 < v:
            out.append(i)
        prev = v
    return out


def _txt_block_lines_marked(lines, flips=()):
    """Строки блока матча для сводки: как _txt_block_lines, но проверки,
    где фора 1 прошла через ноль (минус -> плюс), помечены 🔄 (остальные
    сдвиги форы — 🔴, как обычно)."""
    flip_chks = {lines[i]["chk"] for i in flips} if flips else set()
    out = []
    for l in _compress_lines(lines):
        if "ellipsis" in l:
            out.append("    ··· " + l["ellipsis"] + " ···")
        elif l["chk"] in flip_chks:
            out.append("{}{}   {}".format(MARK_FLIP, _fmt_check_dt(l["chk"]),
                                          _line_body(l)))
        else:
            out.append(_txt_line(l))
    return out


def build_daily_digest_messages(day, flip_blocks, results):
    """Сообщения (HTML) дневной сводки за игровой день day.

    flip_blocks — [(блок матча, индексы переходов), ...]; results — кэш
    итоговых счётов results.json. Карточка оформлена как в архиве
    data/изменения/ГГГГ-ММ-ДД.txt: шапка матча, все проверки от появления
    в линии до начала (со схлопыванием серий), ✅ итоговый счёт; строка,
    где фора 1 прошла через ноль, помечена 🔄. Возвращает список текстов:
    длинные дни режутся на несколько сообщений (лимит Telegram 4096).
    """
    head = ("📊 <b>Фора минус → плюс · игровой день {} (МСК)</b>\n"
            "Матчей с переходом: {} · 🔴 сдвиг форы · 🔄 переход через ноль · "
            "✅ итоговый счёт").format(day.strftime("%d.%m.%Y"), len(flip_blocks))
    cards = []
    for i, (block, flips) in enumerate(flip_blocks, 1):
        lines = list(_match_head_txt(i, block))
        lines += _txt_block_lines_marked(block["lines"], flips)
        lines += _final_lines(block, results)
        cards.append(html.escape("\n".join(lines), quote=False))
    return _pack_digest_messages(head, cards)


def _pack_digest_messages(head, cards, limit=TG_MSG_LIMIT):
    """Собирает заголовок и карточки в сообщения не длиннее limit символов.

    Заголовок head открывает каждое сообщение; если сообщений несколько,
    к нему добавляется «часть i/N». Карточка, которая не влезает в сообщение
    целиком, режется по строкам.
    """
    budget = limit - len(head) - 24  # запас на « · часть 99/99» и склейку
    # 1) нестандартно длинные карточки режем по строкам
    bodies = []
    for card in cards:
        if len(card) <= budget:
            bodies.append(card)
            continue
        chunk, size = [], 0
        for ln in card.split("\n"):
            if chunk and size + len(ln) + 1 > budget:
                bodies.append("\n".join(chunk))
                chunk, size = [], 0
            chunk.append(ln)
            size += len(ln) + 1
        if chunk:
            bodies.append("\n".join(chunk))
    # 2) группируем карточки по сообщениям
    groups, cur, size = [], [], 0
    for body in bodies:
        add = len(body) + (1 if cur else 0)
        if cur and size + add > budget:
            groups.append(cur)
            cur, size = [], 0
            add = len(body)
        cur.append(body)
        size += add
    if cur:
        groups.append(cur)
    total = len(groups)
    out = []
    for i, g in enumerate(groups, 1):
        title = head + (" · часть {}/{}".format(i, total) if total > 1 else "")
        out.append("{}\n<pre>{}</pre>".format(title, "\n".join(g)))
    return out


def maybe_send_daily_digest(data_dir, csv_path, results_path, state,
                            token, chat, now=None):
    """Дневная сводка в Telegram: игры, где фора 1 прошла минус -> плюс.

    За каждый игровой день (дата начала матчей по МСК) собирает сводку из
    полных карточек таких игр (оформление — как в архиве изменений) и один
    раз отправляет её в чат chat.

    День готов к отправке, когда:
      - все матчи дня завершились (последнее начало + GAME_OVER_AFTER);
      - наступил час отправки — 10:00 МСК дня игры (TG_DAILY_HOUR);
      - найдены итоговые счёты всех карточек (ждём не дольше
        TG_DAILY_SCORE_WAIT после конца последнего матча, потом шлём
        без отсутствующих счётов — строки ✅ просто не будет).
    Отправленные дни фиксируются в state.json (ключ tg_daily_sent) и
    повторно не отправляются; дни без переходов отмечаются после конца
    календарного дня (до полуночи в дне ещё может появиться новый матч).
    При первом включении дни старше вчерашнего отмечаются «пропущено» —
    накопленная история одним махом не рассылается.

    Возвращает число отправленных сообщений (0 — отправлять нечего);
    меняет state, но не сохраняет его — это делает вызывающий.
    """
    if not token or not chat:
        return 0
    if not _daily_enabled():
        return 0  # сводка выключена переменной TG_DAILY=0
    now = now or datetime.now(MSK)
    if now.tzinfo is not None:  # история хранит наивное московское время
        now = now.replace(tzinfo=None)
    tg_log_path = os.path.join(data_dir, "tg_log.txt")

    blocks = _match_blocks(_load_history_matches(csv_path))
    results = _load_results(results_path)

    days = {}  # дата начала матчей -> {"blocks": [...], "last_start": dt}
    for b in blocks:
        if b["start"] is None:
            continue
        info = days.setdefault(b["start"].date(), {"blocks": [], "last_start": None})
        info["blocks"].append(b)
        if info["last_start"] is None or b["start"] > info["last_start"]:
            info["last_start"] = b["start"]
    if not days:
        return 0

    sent = state.setdefault("tg_daily_sent", {})
    if not isinstance(sent, dict):
        sent = {}
        state["tg_daily_sent"] = sent
    # подрезаем хвост: храним отметки только за последние 90 дней
    if len(sent) > 90:
        cutoff = (now - timedelta(days=90)).strftime("%Y-%m-%d")
        for k in [k for k in list(sent) if k < cutoff]:
            del sent[k]

    hour = _daily_hour()
    today = now.date()
    sent_msgs = 0
    for day in sorted(days):
        key = day.strftime("%Y-%m-%d")
        if key in sent:
            continue
        info = days[day]
        last_start = info["last_start"]
        ready_at = max(last_start + GAME_OVER_AFTER,
                       datetime(day.year, day.month, day.day, hour))
        day_end = datetime(day.year, day.month, day.day) + timedelta(days=1)

        # анти-спам при первом включении сводки: старую историю не рассылаем
        if day < today - timedelta(days=TG_DAILY_BACKLOG_DAYS):
            sent[key] = "пропущено (старая история)"
            continue

        flip_blocks = []
        for b in info["blocks"]:
            cr = _flip_crossings(b)
            if cr:
                flip_blocks.append((b, cr))
        if not flip_blocks:
            # до конца календарного дня в нём может появиться новый матч
            if now >= day_end:
                sent[key] = "нет переходов"
            continue
        if now < ready_at:
            continue  # матчи дня ещё идут или не настал час отправки

        # ждём итоговые счёты карточек (ESPN), но не бесконечно
        deadline = last_start + GAME_OVER_AFTER + TG_DAILY_SCORE_WAIT
        waiting = [b for b, _ in flip_blocks
                   if not ((results.get(b.get("mid")) or {}).get("score")
                           or (results.get(b.get("mid")) or {}).get("tries", 0)
                           >= SCORE_MAX_TRIES)]
        if waiting and now < deadline:
            continue  # счёты ещё ищутся — попробуем при следующей проверке

        messages = build_daily_digest_messages(day, flip_blocks, results)
        ts = now.strftime("%d.%m.%Y %H:%M:%S")
        ok_all = True
        for text in messages:
            ok, err = send_telegram(token, chat, text)
            if ok:
                sent_msgs += 1
            else:
                ok_all = False
                append_tg_log(tg_log_path, "{} | СВОДКА за {} | ОШИБКА: {}".format(
                    ts, day.strftime("%d.%m.%Y"), err))
                print("[!] Telegram (сводка за {}): {} — повторим при следующей "
                      "проверке".format(day.strftime("%d.%m.%Y"), err),
                      file=sys.stderr)
                break  # день не отмечаем — при следующей проверке повтор
        if ok_all:
            sent[key] = now.strftime("%d.%m.%Y %H:%M")
            append_tg_log(tg_log_path, "{} | СВОДКА за {} | {} с переходом | "
                          "отправлено ({} сообщ.)".format(
                              ts, day.strftime("%d.%m.%Y"),
                              _matches_plural(len(flip_blocks)), len(messages)))
    return sent_msgs


# ----------------------------------------------------------------------------
# Telegram: напоминание за N минут до начала матча (фора минус -> плюс)
# ----------------------------------------------------------------------------

def _flip_remind_before():
    """За сколько минут до начала матча слать напоминание.

    Переменная окружения TG_FLIP_REMIND_BEFORE (целые минуты, например 45);
    по умолчанию — 30.
    """
    raw = os.environ.get("TG_FLIP_REMIND_BEFORE", "").strip()
    if not raw:
        return TG_FLIP_REMIND_BEFORE_DEFAULT
    try:
        value = int(raw)
    except ValueError:
        value = -1
    if value > 0:
        return value
    print("[!] TG_FLIP_REMIND_BEFORE={!r} не понят (нужно целое число минут) "
          "— использую {}".format(raw, TG_FLIP_REMIND_BEFORE_DEFAULT),
          file=sys.stderr)
    return TG_FLIP_REMIND_BEFORE_DEFAULT


def _flip_remind_enabled():
    """Включены ли напоминания: переменная TG_FLIP_REMIND=0 их отключает."""
    return os.environ.get("TG_FLIP_REMIND", "").strip().lower() not in (
        "0", "false", "no", "off")


def _parse_remind_start(entry):
    """Время начала матча из записи напоминания: '2026-11-07 03:00' -> datetime."""
    try:
        return datetime.strptime((entry.get("start") or "").strip(),
                                 "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def _mins_plural(n):
    """'29 минут' / '31 минуту' / '2 минуты'."""
    if n % 10 == 1 and n % 100 != 11:
        return "{} минуту".format(n)
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "{} минуты".format(n)
    return "{} минут".format(n)


def register_flip_reminder(reminders, ev, prev, now, ts):
    """Запоминает игру с переходом форы «минус -> плюс» для напоминания.

    Напоминание имеет смысл, только пока матч не начался и известно время
    его начала. Существующая запись обновляется (время начала могло
    сдвинуться, переход мог повториться), но уже отправленные (sent) и
    отменённые (skip) записи повторно не пересылаются.
    """
    if not _flip_remind_enabled():
        return
    start = _normalize_start(ev.get("start"), now)
    if start is None or now >= start:
        return  # матч уже начался или время начала неизвестно
    was = None
    if isinstance(prev, (list, tuple)) and len(prev) >= 1 and prev[0]:
        was = prev[0]
    entry = reminders.get(ev["id"])
    if entry is None:
        entry = {}
        reminders[ev["id"]] = entry
    entry.update({
        "match": ev["match"],
        "start": start.strftime("%Y-%m-%d %H:%M"),
        "added": ts,
        "flip_ts": ts,
        "fora_from": was or "—",
        "fora_to": ev["f1"] or "—",
    })


def build_flip_reminder_messages(entry, block, flips, now):
    """Сообщения (HTML) напоминания об игре с переходом форы минус -> плюс.

    Шапка: сколько осталось до начала и как прошла фора; ниже — карточка
    игры в оформлении дневной сводки (шапка матча, все проверки линии,
    🔄 на строке перехода, 🔴 на остальных сдвигах), но без итогового
    счёта — матч ещё не сыгран. Возвращает список текстов: длинная
    карточка режется по лимиту Telegram (4096).
    """
    start = _parse_remind_start(entry)
    if start is not None and now < start:
        mins = max(0, int((start - now).total_seconds() // 60))
        title = "🔔 <b>Фора минус → плюс · до начала игры {}</b>".format(
            _mins_plural(mins))
        when = "🕒 Начало {} МСК".format(_fmt_check_dt(start))
    else:
        title = "🔔 <b>Фора минус → плюс · матч уже начался</b>"
        when = "🕒 Начало {} МСК · матч уже начался".format(
            _fmt_check_dt(start) if start else "—")
    head = "\n".join([
        title,
        "🏀 " + html.escape(entry.get("match") or "матч", quote=False),
        "{} · фора 1: {} → {}".format(when, entry.get("fora_from", "—"),
                                      entry.get("fora_to", "—")),
        "🔴 сдвиг форы · 🔄 переход через ноль",
    ])
    if block is not None:
        card_lines = list(_match_head_txt(1, block))
        card_lines += _txt_block_lines_marked(block["lines"], flips)
    else:  # история недоступна — короткая карточка из сохранённых данных
        card_lines = [
            _rule(),
            _display_name(entry.get("match") or "матч"),
            "   фора 1: {} → {} · переход {}".format(
                entry.get("fora_from", "—"), entry.get("fora_to", "—"),
                (entry.get("flip_ts") or "")[:16] or "—"),
        ]
    card = html.escape("\n".join(card_lines), quote=False)
    return _pack_digest_messages(head, [card])


def maybe_send_flip_reminders(data_dir, csv_path, state, state_path,
                              token, chat, now=None):
    """Напоминания в Telegram за N минут до начала матчей с переходом форы.

    Каждая игра, где фора 1 прошла с минуса на плюс, заранее запоминается
    в state.json (ключ flip_reminders, см. register_flip_reminder). Когда
    до начала остаётся TG_FLIP_REMIND_BEFORE минут (по умолчанию 30),
    в чат уходит карточка игры: все проверки линии до текущего момента,
    🔄 — строка перехода, 🔴 — остальные сдвиги. Сайт для этого не нужен —
    напоминание уходит по расписанию, даже если Marathonbet недоступен.

    Правила:
      - если к моменту отправки фора 1 вернулась на минус, напоминание
        отменяется (в чат ничего не уходит, причина — в tg_log.txt);
      - если матч начался раньше, чем удалось отправить (простой GitHub),
        сообщение всё равно уходит с пометкой «матч уже начался»;
        если матч уже завершился (start + GAME_OVER_AFTER) — пропускается:
        его закроет дневная сводка;
      - отправленные (sent) и отменённые (skip) записи не повторяются;
        записи старше TG_FLIP_REMIND_KEEP_DAYS дней удаляются.

    Возвращает число отправленных сообщений. Меняет state и сохраняет его
    сам — сразу после каждой отправки или отметки (вызывающему можно
    сохранять state дополнительно, это безопасно).
    """
    if not token or not chat or not _flip_remind_enabled():
        return 0
    reminders = state.get("flip_reminders")
    if not isinstance(reminders, dict) or not reminders:
        return 0
    now = now or datetime.now(MSK)
    if now.tzinfo is not None:  # история хранит наивное московское время
        now = now.replace(tzinfo=None)
    ts = now.strftime("%d.%m.%Y %H:%M:%S")
    tg_log_path = os.path.join(data_dir, "tg_log.txt")
    before = timedelta(minutes=_flip_remind_before())

    # 1) чистим просроченные записи (матч был несколько дней назад)
    for mid in list(reminders):
        start = _parse_remind_start(reminders[mid])
        if start is None or now > start + timedelta(days=TG_FLIP_REMIND_KEEP_DAYS):
            del reminders[mid]

    # 2) что уже пора отправить (окно «до игры N минут» открылось)
    due = []
    for mid, entry in reminders.items():
        if entry.get("sent") or entry.get("skip"):
            continue
        start = _parse_remind_start(entry)
        if start is not None and now >= start - before:
            due.append((mid, entry, start))
    if not due:
        return 0

    # карточки собираем из history.csv — последние известные проверки
    blocks = {}
    try:
        blocks = {b["mid"]: b
                  for b in _match_blocks(_load_history_matches(csv_path))}
    except Exception as err:  # noqa: BLE001 - карточка не должна ломать отправку
        print("[!] не удалось прочитать историю для напоминаний: {}".format(err),
              file=sys.stderr)

    sent_msgs = 0
    for mid, entry, start in due:
        # матч давно начался/завершился — напоминание уже неактуально
        if now > start + GAME_OVER_AFTER:
            entry["skip"] = "пропущено (матч уже завершился)"
            append_tg_log(tg_log_path, "{} | НАПОМИНАНИЕ | {} | пропущено: "
                          "матч начался {}".format(ts, entry.get("match"),
                                                    entry.get("start")))
            save_state(state_path, state)
            continue
        # фора успела вернуться на минус — напоминать больше не о чем
        cur = state.get(mid)
        cur_f1 = None
        if isinstance(cur, (list, tuple)) and len(cur) >= 1:
            cur_f1 = _fora_float(cur[0])
        if cur_f1 is not None and cur_f1 < 0:
            entry["skip"] = "отменено (фора вернулась на минус)"
            append_tg_log(tg_log_path, "{} | НАПОМИНАНИЕ | {} | отменено: "
                          "фора вернулась на минус ({})".format(
                              ts, entry.get("match"), cur[0]))
            save_state(state_path, state)
            continue

        block = blocks.get(mid)
        flips = _flip_crossings(block) if block else []
        messages = build_flip_reminder_messages(entry, block, flips, now)
        ok_all = True
        for text in messages:
            ok, err = send_telegram(token, chat, text)
            if ok:
                sent_msgs += 1
            else:
                ok_all = False
                append_tg_log(tg_log_path, "{} | НАПОМИНАНИЕ | {} | "
                              "ОШИБКА: {}".format(ts, entry.get("match"), err))
                print("[!] Telegram (напоминание, {}): {} — повторим при "
                      "следующей проверке".format(entry.get("match"), err),
                      file=sys.stderr)
                break
        if ok_all:
            entry["sent"] = ts
            append_tg_log(tg_log_path, "{} | НАПОМИНАНИЕ | {} | начало {} | "
                          "фора 1: {} → {} | отправлено ({} сообщ.)".format(
                              ts, entry.get("match"), entry.get("start"),
                              entry.get("fora_from"), entry.get("fora_to"),
                              len(messages)))
            save_state(state_path, state)
        # при ошибке отметки нет — повторим при следующей проверке
    return sent_msgs


def run_once(data_dir, url, timeout=DEFAULT_TIMEOUT, retries=DEFAULT_RETRIES,
             quiet=False, force=False):
    """Одна проверка. Возвращает словарь со сводкой запуска.

    force=True — проверить линию немедленно, не дожидаясь нового получасового
    слота (без него проверка одна на слот, см. should_check_now).
    """
    os.makedirs(data_dir, exist_ok=True)
    state_path = os.path.join(data_dir, "state.json")
    csv_path = os.path.join(data_dir, "history.csv")
    log_path = os.path.join(data_dir, "log.txt")
    results_path = os.path.join(data_dir, "results.json")

    now = datetime.now(MSK)
    now_naive = now.replace(tzinfo=None)
    ts = now.strftime("%d.%m.%Y %H:%M:%S")

    prev_state = load_state(state_path)  # id -> [f1, k1, f2, k2]

    # Telegram: уведомления «фора прошла через ноль (минус -> плюс)»;
    # включаются секретами TG_TOKEN и TG_CHAT (на GitHub), без них — как раньше
    tg_token = os.environ.get(TG_ENV_TOKEN, "").strip()
    tg_chat = os.environ.get(TG_ENV_CHAT, "").strip()
    tg_log_path = os.path.join(data_dir, "tg_log.txt")
    tg_sent = 0

    # Telegram: напоминание за N минут до начала матча, в котором фора 1
    # проходила через ноль «минус -> плюс». Сайт для него не нужен, поэтому
    # проверка стоит ДО шлюза получасовых слотов: караульный из monitor.yml
    # будит скрипт каждые 2 минуты, и напоминание уходит вовремя (за ~30 мин
    # до начала), а не в момент ближайшей проверки линии.

    if tg_token and tg_chat and _flip_remind_enabled():
        try:
            tg_sent += maybe_send_flip_reminders(
                data_dir, csv_path, prev_state, state_path,
                token=tg_token, chat=tg_chat, now=now)
        except Exception as err:  # noqa: BLE001 - напоминание не должно ломать проверку
            print("[!] не удалось отправить напоминания: {}".format(err),
                  file=sys.stderr)

    if not force and not should_check_now(state_path, now=now_naive):
        summary = ("Пропуск {} МСК: в этом получасовом интервале проверка уже "
                   "была — расписание «раз в 30 минут» соблюдено.".format(ts))
        if tg_sent:
            summary += " В Telegram отправлено: {}.".format(tg_sent)
        if not quiet:
            print(summary)
        return {"ok": True, "skipped": True, "summary": summary}

    tg_flips = []
    pending = prev_state.get("tg_pending") \
        if isinstance(prev_state.get("tg_pending"), dict) else {}

    # игры с переходом форы — кандидаты на напоминание за N минут до начала
    reminders = prev_state.get("flip_reminders")
    if not isinstance(reminders, dict):
        reminders = {}
        prev_state["flip_reminders"] = reminders

    # Одноразовый тест связи: при первом запуске с настроенным Telegram
    # шлём короткое подтверждение в канал; флаг tg_test_sent в state.json
    # не даёт повторяться. Локальные запуски без TG_TOKEN/TG_CHAT блок
    # не выполняют вовсе.
    if tg_token and tg_chat and not prev_state.get("tg_test_sent"):
        _ok, _err = send_telegram(
            tg_token, tg_chat,
            "Проверка связи: уведомления Telegram подключены. "
            "При переходе форы через ноль «минус → плюс» сообщение "
            "придёт в этот канал.")
        prev_state["tg_test_sent"] = ts
        if _ok:
            append_tg_log(tg_log_path, "{} | тест связи | отправлено".format(ts))
        else:
            append_tg_log(tg_log_path,
                          "{} | тест связи | ОШИБКА: {}".format(ts, _err))
            print("[!] Telegram (тест связи): {}".format(_err), file=sys.stderr)

    # Telegram: дневная сводка «фора минус -> плюс» — полные карточки игр
    # минувшего игрового дня в том же оформлении, что и архив
    # data/изменения/ (все проверки, 🔴 сдвиги, 🔄 переход, ✅ счёт).
    # Отправляется теми же секретами TG_TOKEN/TG_CHAT. Сводке не нужен сайт —
    # она собирается из локальной истории, поэтому вызывается ДО загрузки
    # страницы и уходит по расписанию даже когда Marathonbet недоступен.
    if tg_token and tg_chat:
        try:
            digest_sent = maybe_send_daily_digest(
                data_dir, csv_path, results_path, prev_state,
                token=tg_token, chat=tg_chat, now=now)
            if digest_sent:
                tg_sent += digest_sent
                # день зафиксирован как отправленный — сохраняем сразу:
                # если проверка ниже упадёт, сводка не ушлётся повторно
                save_state(state_path, prev_state)
        except Exception as err:  # noqa: BLE001 - сводка не должна ломать проверку
            print("[!] не удалось отправить дневную сводку: {}".format(err),
                  file=sys.stderr)

    try:
        page_html = fetch_page(url, timeout=timeout, retries=retries)
        events = parse_events(page_html)
        if not events:
            raise RuntimeError("на странице не найдено ни одного матча — "
                               "возможно, сайт изменил разметку")
    except Exception as err:  # noqa: BLE001
        msg = "[!] {} — ОШИБКА: {}".format(ts, err)
        append_log(log_path, msg)
        print(msg, file=sys.stderr)
        return {"ok": False, "error": str(err)}

    stats = {"total": len(events), "new": 0, "changed": 0, "same": 0, "noline": 0}

    log_lines = ["=== {} МСК | матчей на странице: {} ===".format(ts, len(events))]
    for ev in events:
        cur = snapshot_tuple(ev)  # полное состояние: [фора1, кэф1, фора2, кэф2]
        prev = prev_state.get(ev["id"])
        # сравниваем ТОЛЬКО форы (индексы 0 и 2); кэфы не считаются изменением
        same_fora = (isinstance(prev, list) and len(prev) >= 3
                     and (ev["f1"], ev["f2"]) == (prev[0], prev[2]))

        if prev is None:
            status = "НОВЫЙ МАТЧ"
            stats["new"] += 1
            detail = fmt_fora(ev)
        elif same_fora:
            status = "БЕЗ ИЗМЕНЕНИЙ"
            stats["same"] += 1
            detail = fmt_fora(ev)
        else:
            status = "ИЗМЕНЕНИЕ"
            stats["changed"] += 1
            detail = "было [{}/{}] → стало [{}/{}]; ".format(
                prev[0] or "—", prev[2] or "—",
                ev["f1"] or "—", ev["f2"] or "—")
            detail += fmt_changes(prev, ev)
        if ev["f1"] is None and ev["f2"] is None:
            stats["noline"] += 1

        if not ev["live"] and detect_minus_to_plus(prev, ev):
            tg_flips.append({
                "match": ev["match"], "start": ev["start"], "live": ev["live"],
                "prev": list(prev) if isinstance(prev, (list, tuple)) else [],
                "cur": [ev["f1"], ev["k1"], ev["f2"], ev["k2"]],
            })
            # запоминаем игру: за N минут до её начала придёт напоминание 🔔
            if tg_token and tg_chat:
                register_flip_reminder(reminders, ev, prev, now_naive, ts)
        live_tag = " [LIVE]" if ev["live"] else ""
        log_lines.append("{}{} | {}: {}".format(ev["start"], live_tag, ev["match"], detail))

        append_csv(csv_path, [
            ts, ev["id"], ev["match"], ev["start"],
            ev["f1"] or "", ev["k1"] or "",
            ev["f2"] or "", ev["k2"] or "",
            status,
        ])
        # обновляем состояние (+ время проверки — для «Было (…)» в Telegram)
        prev_state[ev["id"]] = list(cur) + [ts]

    # Telegram: повтор неудачных отправок + новое сообщение о переходах
    if tg_flips or pending:
        if pending:
            for stamp in sorted(list(pending)):
                ok, err = send_telegram(tg_token, tg_chat, pending[stamp]["text"])
                if ok:
                    for ln in pending[stamp]["loglines"]:
                        append_tg_log(tg_log_path, ln + " | отправлено (повтор)")
                    tg_sent += 1
                    del pending[stamp]
                else:
                    print("[!] Telegram (повтор от {}): {}".format(stamp, err),
                          file=sys.stderr)
                    break  # сеть/API лежит — остальные тоже не пройдут
        if tg_flips and tg_token and tg_chat:
            text = build_flip_message(tg_flips, ts)
            loglines = [_tg_flip_logline(f, ts) for f in tg_flips]
            ok, err = send_telegram(tg_token, tg_chat, text)
            if ok:
                for ln in loglines:
                    append_tg_log(tg_log_path, ln + " | отправлено")
                tg_sent += 1
            else:
                pending[ts] = {"text": text, "loglines": loglines}
                for ln in loglines:
                    append_tg_log(tg_log_path, ln + " | ОШИБКА: {}".format(err))
                print("[!] Telegram: {} — повторим при следующей проверке".format(err),
                      file=sys.stderr)
        elif tg_flips:
            print("[!] Telegram не настроен (переменные окружения {} и {}): "
                  "пропущено уведомление о {} переходе(ах) форы через ноль".format(
                      TG_ENV_TOKEN, TG_ENV_CHAT, len(tg_flips)), file=sys.stderr)
        if pending:
            prev_state["tg_pending"] = pending
        else:
            prev_state.pop("tg_pending", None)

    # Telegram: напоминания 🔔 — второй проход. Переходы, найденные только что
    # (окно «до игры N минут» уже открыто), уходят сразу, не дожидаясь
    # следующего пробуждения караульного; заодно повторяются неудачные
    # отправки первого прохода.
    if tg_token and tg_chat and _flip_remind_enabled():
        try:
            tg_sent += maybe_send_flip_reminders(
                data_dir, csv_path, prev_state, state_path,
                token=tg_token, chat=tg_chat, now=now)
        except Exception as err:  # noqa: BLE001 - напоминание не должно ломать проверку
            print("[!] не удалось отправить напоминания: {}".format(err),
                  file=sys.stderr)

    # журнал log.txt: пересборка из history.csv со схлопыванием серий
    # «без изменений»; если пересборка не удалась — пишем сырой лог как раньше
    try:
        build_log_txt(csv_path, log_path)
    except Exception as err:  # noqa: BLE001 - журнал не должен ломать проверку
        print("[!] не удалось пересобрать log.txt: {}".format(err),
              file=sys.stderr)
        append_log(log_path, "\n".join(log_lines))
    # метка точного расписания: в этом получасовом слоте проверка выполнена
    if reminders:
        prev_state["flip_reminders"] = reminders
    else:
        prev_state.pop("flip_reminders", None)
    prev_state["last_check"] = now.strftime("%Y-%m-%d %H:%M:%S")
    save_state(state_path, prev_state)

    # отчёты: динамика форы по каждой игре от появления до начала (txt + html)
    try:
        build_line_report(csv_path, os.path.join(data_dir, "report.txt"),
                          html_path=os.path.join(data_dir, "report.html"))
    except Exception as err:  # noqa: BLE001 - отчёт не должен ломать проверку
        print("[!] не удалось построить отчёты: {}".format(err), file=sys.stderr)

    # итоговые счёты завершившихся матчей (кэш data/results.json)
    try:
        found_scores = fetch_final_scores(csv_path, results_path)
        if found_scores:
            print("Найдено итоговых счётов: {}".format(found_scores))
    except Exception as err:  # noqa: BLE001 - счёты не должны ломать проверку
        print("[!] не удалось получить итоговые счёты: {}".format(err),
              file=sys.stderr)

    # архив изменений по игровым дням: data/изменения/ГГГГ-ММ-ДД.txt
    try:
        build_changes_archive(csv_path, os.path.join(data_dir, "изменения"),
                              results_path=results_path)
    except Exception as err:  # noqa: BLE001 - архив не должен ломать проверку
        print("[!] не удалось построить архив изменений: {}".format(err),
              file=sys.stderr)

    # полные отчёты по игровым дням: data/report/5.11.txt, 6.11.txt, ...
    try:
        build_day_reports(csv_path, os.path.join(data_dir, "report"))
    except Exception as err:  # noqa: BLE001 - отчёты не должны ломать проверку
        print("[!] не удалось построить отчёты по игровым дням: {}".format(err),
              file=sys.stderr)

    summary = ("Проверка {} МСК: матчей {}, новых {}, изменений {}, "
               "без изменений {} (без линии {}).".format(
                   ts, stats["total"], stats["new"], stats["changed"],
                   stats["same"], stats["noline"]))
    if tg_sent:
        summary += " В Telegram отправлено: {}.".format(tg_sent)
    if not quiet:
        print(summary)
    return {"ok": True, "stats": stats, "summary": summary}


# ----------------------------------------------------------------------------
# Точка входа
# ----------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Мониторинг фор NBA на Marathonbet: лог изменений по каждой игре.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="одна проверка и выход")
    mode.add_argument("--loop", action="store_true",
                      help="вечный цикл: проверка каждые --interval секунд")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL,
                        help="интервал цикла в секундах (по умолчанию 1800 = 30 мин)")
    parser.add_argument("--url", default=DEFAULT_URL, help="адрес страницы с линией")
    parser.add_argument("--data-dir", default=None,
                        help="папка для history.csv / log.txt / state.json "
                             "(по умолчанию — рядом со скриптом)")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    parser.add_argument("--retries", type=int, default=DEFAULT_RETRIES)
    parser.add_argument("--force", action="store_true",
                        help="проверить немедленно, не дожидаясь нового "
                             "получасового слота (или env FORCE_CHECK=1)")
    args = parser.parse_args()

    # Чтобы кириллица не ломалась в консоли Windows
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

    data_dir = args.data_dir or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "marathon_fora_data")

    force = (args.force or os.environ.get("FORCE_CHECK", "").strip().lower()
             in ("1", "true", "yes"))

    if args.loop:
        print("Запущен вечный цикл: пробуждение каждые {} сек, проверка линии "
              "один раз в получасовой слот. Остановка — Ctrl+C.".format(
                  args.interval))
        pending_force = force  # форс действует только на первый запуск цикла
        while True:
            try:
                run_once(data_dir, args.url, timeout=args.timeout,
                         retries=args.retries, force=pending_force)
                pending_force = False
            except KeyboardInterrupt:
                raise
            except Exception as err:  # noqa: BLE001 - цикл не должен падать
                print("Ошибка цикла: {}".format(err), file=sys.stderr)
            try:
                time.sleep(args.interval)
            except KeyboardInterrupt:
                print("Остановлено пользователем.")
                return
    else:
        result = run_once(data_dir, args.url, timeout=args.timeout,
                          retries=args.retries, force=force)
        sys.exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Остановлено пользователем.")
