#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка build_line_report / build_changes_archive / build_day_reports:
формат строки, фильтр проверок после начала матча, пометка 🔴/красной строкой
ТОЛЬКО сдвигов форы (кэфы не считаются), дневные файлы 5.11.txt, 6.11.txt,
итоговые счёты, архив только .txt, точное расписание (шлюз получасовых слотов).
Плюс дневная сводка «фора минус -> плюс»: детектор переходов, карточки с 🔄,
готовность дня, счёты, анти-спам истории, отметки в state.json.
Плюс напоминание за 30 минут до игры: окно отправки, карточка без счёта,
отмена при возврате форы на минус, пропуск завершившихся матчей,
регистрация и отключение переменными окружения."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from marathon_fora_monitor import (build_line_report, build_changes_archive,  # noqa: E402
                                   build_day_reports, _final_lines,
                                   _match_abbrs, _save_results)

HEADER = "время проверки;id матча;матч;начало (МСК);фора 1;кэф 1;фора 2;кэф 2;статус"
ROWS = [
    # A: старт '05 ноя 03:00'; вторая проверка — сдвиг форы (должна стать красной)
    "04.11.2026 23:57:35;1;А - Б;05 ноя 03:00;+4.5;1.80;-4.5;2.00;НОВЫЙ МАТЧ",
    "05.11.2026 01:00:00;1;А - Б;03:00;+3.5;1.80;-3.5;2.00;ИЗМЕНЕНИЕ",
    "05.11.2026 05:00:00;1;А - Б;03:00;+3.5;1.80;-3.5;2.00;БЕЗ ИЗМЕНЕНИЙ",
    # B: только время старта '06:30' (старт 05.11 06:30); одна проверка в отчёте
    "04.11.2026 23:57:35;2;В - Г;06:30;+1.5;1.90;-1.5;1.90;НОВЫЙ МАТЧ",
    "05.11.2026 06:45:00;2;В - Г;06:30;+1.5;1.90;-1.5;1.90;БЕЗ ИЗМЕНЕНИЙ",
    # C: без форы
    "04.11.2026 23:57:35;3;Д - Е;05 ноя 05:00;;;;;НОВЫЙ МАТЧ",
    # D: кэфы сдвинулись, форы те же — НЕ красная
    "04.11.2026 23:57:35;4;Ж - З;05 ноя 05:30;+2.5;1.90;-2.5;1.90;НОВЫЙ МАТЧ",
    "05.11.2026 01:30:00;4;Ж - З;05:30;+2.5;1.95;-2.5;1.85;БЕЗ ИЗМЕНЕНИЙ",
    # E: матч следующего игрового дня (6.11)
    "04.11.2026 23:57:35;5;И - К;06 ноя 03:00;+2.0;1.85;-2.0;1.95;НОВЫЙ МАТЧ",
    "05.11.2026 01:00:00;5;И - К;03:00;+2.0;1.85;-2.0;1.95;БЕЗ ИЗМЕНЕНИЙ",
    # F: фора не менялась 5,5 ч -> серия схлопывается (первая проверка + ···)
    "04.11.2026 20:00:00;6;Л - М;05 ноя 03:00;+1.0;1.90;-1.0;1.90;НОВЫЙ МАТЧ",
    "04.11.2026 21:00:00;6;Л - М;03:00;+1.0;1.90;-1.0;1.90;БЕЗ ИЗМЕНЕНИЙ",
    "04.11.2026 22:00:00;6;Л - М;03:00;+1.0;1.90;-1.0;1.90;БЕЗ ИЗМЕНЕНИЙ",
    "04.11.2026 23:00:00;6;Л - М;03:00;+1.0;1.90;-1.0;1.90;БЕЗ ИЗМЕНЕНИЙ",
    "05.11.2026 00:30:00;6;Л - М;03:00;+1.0;1.90;-1.0;1.90;БЕЗ ИЗМЕНЕНИЙ",
    "05.11.2026 01:30:00;6;Л - М;03:00;+1.0;1.91;-1.0;1.89;БЕЗ ИЗМЕНЕНИЙ",
    # G: серия без изменений 1,5 ч (< 2 ч) -> показывается целиком
    "04.11.2026 23:00:00;7;Н - О;05 ноя 05:30;+2.0;1.85;-2.0;1.95;НОВЫЙ МАТЧ",
    "05.11.2026 00:00:00;7;Н - О;05:30;+2.0;1.85;-2.0;1.95;БЕЗ ИЗМЕНЕНИЙ",
    "05.11.2026 00:30:00;7;Н - О;05:30;+2.0;1.85;-2.0;1.95;БЕЗ ИЗМЕНЕНИЙ",
]


def main():
    tmpdir = tempfile.mkdtemp()
    csv_path = os.path.join(tmpdir, "history.csv")
    with open(csv_path, "w", encoding="utf-8-sig") as f:
        f.write(HEADER + "\n")
        for r in ROWS:
            f.write(r + "\n")
    out = os.path.join(tmpdir, "report.txt")
    html_out = os.path.join(tmpdir, "report.html")
    n = build_line_report(csv_path, out, html_path=html_out)
    text = open(out, encoding="utf-8").read()
    html_text = open(html_out, encoding="utf-8").read()
    print(text)
    print("--- HTML (фрагмент) ---")
    print("\n".join(html_text.splitlines()[:5]))
    ok = True

    def fail(msg):
        nonlocal_ok[0] = False
        print("FAIL: " + msg)

    nonlocal_ok = [True]

    if n != 7:
        fail("матчей {} != 7".format(n))
    if "А – Б" not in text:
        fail("нет шапки матча A")
    if "04 ноя 23:57   [+4.5 (1.80) / -4.5 (2.00)]" not in text:
        fail("строка матча A не найдена или неверный формат")
    if not any(l.startswith("🔴  05 ноя 01:00")
               and "[+3.5 (1.80) / -3.5 (2.00)]" in l
               for l in text.splitlines()):
        fail("сдвиг форы не помечен 🔴 (A, вторая проверка)")
    if any(l.startswith("🔴  04 ноя 23:57") for l in text.splitlines()):
        fail("первая проверка помечена как изменение (A)")
    if any(l.startswith("🔴  05 ноя 01:30") for l in text.splitlines()):
        fail("движение кэфов помечено как изменение (D)")
    if "05 ноя 01:30   [+2.5 (1.95) / -2.5 (1.85)]" not in text:
        fail("строка с новыми кэфами потеряна (D)")
    if "05 ноя 05:00   [" in text:
        fail("проверка после начала матча попала в отчёт (A)")
    if "05 ноя 06:45   [" in text:
        fail("проверка после начала матча попала в отчёт (B)")
    if "[— / —]" not in text:
        fail("матч без форы отображён неверно")
    if not (text.find("А – Б") < text.find("Д – Е") < text.find("Ж – З")
            < text.find("В – Г")):
        fail("неверный порядок матчей (А 03:00, Д 05:00, Ж 05:30, В 06:30)")
    # схлопывание серий без изменений: 2 часа и дольше
    if "04 ноя 20:00   [+1.0 (1.90) / -1.0 (1.90)]" not in text:
        fail("первая проверка матча F потеряна")
    if "··· далее 5 проверок без изменений (последняя 05 ноя 01:30) ···" not in text:
        fail("серия без изменений 5,5 ч не схлопнута (F)")
    if "04 ноя 21:00   [" in text or "04 ноя 22:00   [" in text:
        fail("промежуточные проверки длинной серии не убраны (F)")
    if "04 ноя 23:00   [+2.0 (1.85) / -2.0 (1.95)]" not in text:
        fail("короткая серия не должна схлопываться (G, первая строка)")
    if "··· ещё 2 проверки — линия та же (последняя 05 ноя 00:30) ···" not in text:
        fail("два одинаковых повтора G должны схлопываться в многоточие "
             "(правило одинаковых строк, см. README)")
    if "··· далее 2 проверки" in text:
        fail("серия 1,5 ч схлопнута, хотя прошла меньше 2 часов (G)")
    # HTML-версия
    changed_cnt = html_text.count('class="line changed"')
    if changed_cnt != 1:
        fail("в HTML красных строк {} != 1".format(changed_cnt))
    if "🔴" in html_text:
        fail("в HTML не должно быть маркера 🔴 (он только для txt)")
    if "05 ноя 01:00   [+3.5 (1.80) / -3.5 (2.00)]" not in html_text:
        fail("в HTML нет строки сдвига форы")
    if "А – Б" not in html_text:
        fail("в HTML нет шапки матча A")
    if 'class="hidden"' not in html_text:
        fail("в HTML нет строки-многоточия со схлопнутой серией")
    # архив изменений по игровым дням
    arch_dir = os.path.join(tmpdir, "изменения")
    # кэш итоговых счётов: матч 1 (А - Б) завершился 126:115,
    # матч 4 (Ж - З, без сдвигов — в архив не попадает) — 100:99 (OT)
    results_path = os.path.join(tmpdir, "results.json")
    _save_results(results_path, {
        "1": {"score": "126:115", "ot": False, "tries": 1},
        "4": {"score": "100:99", "ot": True, "tries": 1},
    })
    written = build_changes_archive(csv_path, arch_dir, results_path=results_path)
    names = sorted(os.path.basename(p) for p in written)
    if names != ["2026-11-05.txt"]:
        fail("файлы архива: {} != ['2026-11-05.txt']".format(names))
    day_txt = open(os.path.join(arch_dir, "2026-11-05.txt"), encoding="utf-8").read()
    if "ИГРОВОЙ ДЕНЬ 05.11.2026 (МСК) — ИГРЫ СО СДВИГАМИ ФОРЫ" not in day_txt:
        fail("неверная шапка дневного файла")
    if "Игр со сдвигами: 1 · сдвигов форы: 1" not in day_txt:
        fail("неверная статистика в шапке архива")
    if "1. А – Б" not in day_txt:
        fail("в архиве нет заголовка матча A")
    if "начало 05 ноя 03:00 · проверок: 2 · сдвигов форы: 1" not in day_txt:
        fail("неверная строка статистики матча A")
    if not any(l.startswith("🔴  05 ноя 01:00")
               and "[+3.5 (1.80) / -3.5 (2.00)]" in l
               for l in day_txt.splitlines()):
        fail("в архиве нет 🔴 строки сдвига")
    if "Ж - З" in day_txt:
        fail("в архив попала игра без сдвига форы (D)")
    if os.path.exists(os.path.join(arch_dir, "2026-11-05.html")):
        fail("архив создал .html, хотя должен только .txt")
    # итоговый счёт после матча
    if "Итоговый счёт: 126:115" not in day_txt:
        fail("в архиве нет итогового счёта (А - Б)")
    if "Итоговый счёт: 126:115 (овертайм)" in day_txt:
        fail("овертайм отмечен без овертайма (А - Б)")
    if "Итоговый счёт: 100:99" in day_txt:
        fail("счёт игры без сдвигов попал в архив (Ж - З)")
    fl = _final_lines({"mid": "5"}, {"5": {"score": "100:99", "ot": True}})
    if fl != ["✅  Итоговый счёт: 100:99 (овертайм)"]:
        fail("неверная строка счёта с овертаймом: {}".format(fl))
    if _final_lines({"mid": "9"}, {"5": {"score": "100:99", "ot": True}}) != []:
        fail("для матча без счёта вернулась непустая строка")
    # распознавание команд
    if _match_abbrs("Вашингтон Уизардс - Атланта Хокс") != ("WAS", "ATL"):
        fail("неверные аббревиатуры (Вашингтон/Атланта)")
    if _match_abbrs("Лос-Анджелес Клипперс - Майами Хит") != ("LAC", "MIA"):
        fail("дефис без пробелов разрезал название (Клипперс)")
    if _match_abbrs("Неизвестная команда - Майами Хит") is not None:
        fail("неизвестная команда должна давать None")
    # парсер ESPN (фейковый ответ: 1 завершён с OT, 1 незавершён)
    import json as _json
    import marathon_fora_monitor as mfm
    fake = _json.dumps({"events": [
        {"competitions": [{"competitors": [
            {"homeAway": "home", "team": {"abbreviation": "WAS"}, "score": "105"},
            {"homeAway": "away", "team": {"abbreviation": "ATL"}, "score": "120"},
        ]}],
         "status": {"period": 5, "type": {"completed": True,
                                          "description": "Final/OT"}}},
        {"competitions": [{"competitors": [
            {"homeAway": "home", "team": {"abbreviation": "BOS"}, "score": "10"},
            {"homeAway": "away", "team": {"abbreviation": "MIL"}, "score": "8"},
        ]}],
         "status": {"period": 2, "type": {"completed": False,
                                          "description": "2nd Quarter"}}},
    ]}).encode("utf-8")

    class _Resp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return fake
    orig_urlopen = mfm.urllib.request.urlopen
    mfm.urllib.request.urlopen = lambda req, timeout=None: _Resp()
    try:
        from datetime import date as _date
        board = mfm._fetch_espn_scoreboard(_date(2026, 11, 4))
    finally:
        mfm.urllib.request.urlopen = orig_urlopen
    key = frozenset(("WAS", "ATL"))
    if key not in board:
        fail("ESPN-парсер: завершённый матч не найден")
    else:
        if board[key]["scores"] != {"WAS": 105, "ATL": 120}:
            fail("ESPN-парсер: неверные счёты: {}".format(board[key]["scores"]))
        if not board[key]["ot"]:
            fail("ESPN-парсер: овертайм не определён (period 5)")
    if frozenset(("BOS", "MIL")) in board:
        fail("ESPN-парсер: незавершённый матч попал в итоги")
    # точное расписание: одна проверка на получасовой слот
    from datetime import datetime as _dt
    if mfm.slot_start(_dt(2026, 11, 5, 10, 14, 59)) != _dt(2026, 11, 5, 10, 0):
        fail("slot_start: 10:14:59 должен давать 10:00")
    if mfm.slot_start(_dt(2026, 11, 5, 10, 47, 0)) != _dt(2026, 11, 5, 10, 30):
        fail("slot_start: 10:47 должен давать 10:30")
    if mfm.slot_start(_dt(2026, 11, 5, 23, 59, 59)) != _dt(2026, 11, 5, 23, 30):
        fail("slot_start: 23:59 должен давать 23:30")
    state_path = os.path.join(tmpdir, "state.json")
    if not mfm.should_check_now(state_path, now=_dt(2026, 11, 5, 10, 14)):
        fail("пустой state: проверка должна быть разрешена")
    mfm.save_state(state_path, {"1": ["+1.5", "1.9", "-1.5", "1.9"],
                                "last_check": "2026-11-05 10:05:00"})
    if mfm.should_check_now(state_path, now=_dt(2026, 11, 5, 10, 14)):
        fail("тот же слот (10:05 -> 10:14): проверка должна пропускаться")
    if mfm.should_check_now(state_path, now=_dt(2026, 11, 5, 10, 29, 59)):
        fail("тот же слот (10:05 -> 10:29:59): проверка должна пропускаться")
    if not mfm.should_check_now(state_path, now=_dt(2026, 11, 5, 10, 30)):
        fail("новый слот (10:05 -> 10:30): проверка должна выполняться")
    if not mfm.should_check_now(state_path, now=_dt(2026, 11, 5, 11, 0, 1)):
        fail("новый слот (10:05 -> 11:00): проверка должна выполняться")
    mfm.save_state(state_path, {"last_check": "мусор"})
    if not mfm.should_check_now(state_path, now=_dt(2026, 11, 5, 10, 14)):
        fail("испорченная метка: проверка должна выполняться")
    # полные дневные отчёты data/report/5.11.txt, 6.11.txt
    rep_dir = os.path.join(tmpdir, "report")
    written_rep = build_day_reports(csv_path, rep_dir)
    rep_names = sorted(os.path.basename(p) for p in written_rep)
    if rep_names != ["5.11.txt", "6.11.txt"]:
        fail("файлы дневных отчётов: {} != ['5.11.txt', '6.11.txt']".format(rep_names))
    d5 = open(os.path.join(rep_dir, "5.11.txt"), encoding="utf-8").read()
    d6 = open(os.path.join(rep_dir, "6.11.txt"), encoding="utf-8").read()
    if "ИГРОВОЙ ДЕНЬ 05.11.2026 (МСК) — ВСЕ ИГРЫ ДНЯ" not in d5:
        fail("неверная шапка дневного отчёта 5.11.txt")
    if "Игр: 6 · со сдвигами форы: 1" not in d5:
        fail("неверная статистика в шапке 5.11.txt")
    for g in ("А – Б", "В – Г", "Д – Е", "Ж – З", "Л – М", "Н – О"):
        if g not in d5:
            fail("в 5.11.txt нет игры {}".format(g))
    if "··· далее 5 проверок без изменений" not in d5:
        fail("в 5.11.txt длинная серия не схлопнута (Л - М)")
    if "И – К" in d5:
        fail("в 5.11.txt попала игра другого дня (И - К)")
    if not any(l.startswith("🔴  05 ноя 01:00")
               and "[+3.5 (1.80) / -3.5 (2.00)]" in l
               for l in d5.splitlines()):
        fail("в 5.11.txt сдвиг форы не помечен 🔴")
    if "05 ноя 05:00   [" in d5:
        fail("в 5.11.txt попала проверка после начала матча (А)")
    if "05 ноя 06:45   [" in d5:
        fail("в 5.11.txt попала проверка после закрытия линии (В - Г)")
    if "ИГРОВОЙ ДЕНЬ 06.11.2026" not in d6 or "И – К" not in d6:
        fail("6.11.txt должен содержать только И - К")
    if "А – Б" in d6:
        fail("в 6.11.txt попала игра другого дня (А - Б)")

    # ---- Дневная сводка «фора минус -> плюс» в Telegram ----
    digest_rows = [
        # 18: день 05.11 — переход был, но день старше «вчера» (не рассылаем)
        "04.11.2026 20:00:00;18;Детройт Пистонс - Торонто Рэпторс;05 ноя 03:00;-1.5;1.90;+1.5;1.90;НОВЫЙ МАТЧ",
        "04.11.2026 22:00:00;18;Детройт Пистонс - Торонто Рэпторс;03:00;+1.5;1.88;-1.5;1.92;ИЗМЕНЕНИЕ",
        # 19: день 06.11 — переход минус -> плюс (вчерашний день: рассылается)
        "05.11.2026 20:00:00;19;Юта Джаз - Денвер Наггетс;06 ноя 03:00;-1.5;1.90;+1.5;1.90;НОВЫЙ МАТЧ",
        "05.11.2026 22:00:00;19;Юта Джаз - Денвер Наггетс;03:00;+2.5;1.87;-2.5;1.92;ИЗМЕНЕНИЕ",
        # 20: день 07.11 — переход + обычные сдвиги (карточка сводки)
        "06.11.2026 20:00:00;20;Чикаго Буллз - Индиана Пэйсерс;07 ноя 03:00;-3.5;1.90;+3.5;1.90;НОВЫЙ МАТЧ",
        "06.11.2026 21:30:00;20;Чикаго Буллз - Индиана Пэйсерс;03:00;-1.5;1.95;+1.5;1.85;ИЗМЕНЕНИЕ",
        "06.11.2026 23:00:00;20;Чикаго Буллз - Индиана Пэйсерс;03:00;+1.5;1.85;-1.5;1.94;ИЗМЕНЕНИЕ",
        "07.11.2026 01:00:00;20;Чикаго Буллз - Индиана Пэйсерс;03:00;+1.5;1.90;-1.5;1.90;БЕЗ ИЗМЕНЕНИЙ",
        "07.11.2026 02:30:00;20;Чикаго Буллз - Индиана Пэйсерс;03:00;+2.5;1.87;-2.5;1.92;ИЗМЕНЕНИЕ",
        # 21: день 07.11 — сдвиг форы без перехода через ноль (в сводку не попадает)
        "06.11.2026 20:00:00;21;Шарлотт Хорнетс - Бруклин Нетс;07 ноя 04:00;-6.5;1.91;+6.5;1.89;НОВЫЙ МАТЧ",
        "06.11.2026 22:00:00;21;Шарлотт Хорнетс - Бруклин Нетс;04:00;-5.5;1.88;+5.5;1.92;ИЗМЕНЕНИЕ",
        # 22: день 07.11 — ОБРАТНЫЙ переход плюс -> минус (не считается)
        "06.11.2026 20:00:00;22;Милуоки Бакс - Орландо Мэджик;07 ноя 05:00;+1.5;1.90;-1.5;1.90;НОВЫЙ МАТЧ",
        "06.11.2026 22:30:00;22;Милуоки Бакс - Орландо Мэджик;05:00;-1.5;1.85;+1.5;1.95;ИЗМЕНЕНИЕ",
        # 23: день 08.11 — переход, итоговый счёт сначала не найден
        "07.11.2026 20:00:00;23;Хьюстон Рокетс - Мемфис Гриззлис;08 ноя 03:00;-2.5;1.90;+2.5;1.90;НОВЫЙ МАТЧ",
        "07.11.2026 22:00:00;23;Хьюстон Рокетс - Мемфис Гриззлис;03:00;+1.5;1.88;-1.5;1.92;ИЗМЕНЕНИЕ",
        # 24: день 09.11 — сдвиги есть, переходов нет
        "08.11.2026 20:00:00;24;Атланта Хокс - Бостон Селтикс;09 ноя 03:00;-4.5;1.90;+4.5;1.90;НОВЫЙ МАТЧ",
        "08.11.2026 22:00:00;24;Атланта Хокс - Бостон Селтикс;03:00;-3.5;1.88;+3.5;1.92;ИЗМЕНЕНИЕ",
        # 25: день 10.11 — переход через «пустую» проверку без линии
        "09.11.2026 20:00:00;25;Нью-Йорк Никс - Филадельфия 76-е;10 ноя 03:00;-1.5;1.90;+1.5;1.90;НОВЫЙ МАТЧ",
        "09.11.2026 22:00:00;25;Нью-Йорк Никс - Филадельфия 76-е;03:00;;;;;БЕЗ ИЗМЕНЕНИЙ",
        "09.11.2026 23:00:00;25;Нью-Йорк Никс - Филадельфия 76-е;03:00;+1.5;1.88;-1.5;1.92;ИЗМЕНЕНИЕ",
    ]
    digest_csv = os.path.join(tmpdir, "digest_history.csv")
    with open(digest_csv, "w", encoding="utf-8-sig") as f:
        f.write(HEADER + "\n")
        for r in digest_rows:
            f.write(r + "\n")
    digest_results = os.path.join(tmpdir, "digest_results.json")
    _save_results(digest_results, {
        "18": {"score": "99:101", "ot": False, "tries": 1},
        "19": {"score": "101:99", "ot": False, "tries": 1},
        "20": {"score": "108:107", "ot": False, "tries": 1},
        "23": {"score": None, "ot": False, "tries": 2},
    })
    dblocks = mfm._match_blocks(mfm._load_history_matches(digest_csv))
    by_id = {b["mid"]: b for b in dblocks}
    # детектор переходов минус -> плюс
    if mfm._flip_crossings(by_id["20"]) != [2]:
        fail("переход -1.5 -> +1.5 (матч 20) не найден или неверный индекс")
    if mfm._flip_crossings(by_id["18"]) != [1]:
        fail("переход матча 18 не найден")
    if mfm._flip_crossings(by_id["21"]):
        fail("сдвиг -6.5 -> -5.5 ошибочно посчитан переходом (21)")
    if mfm._flip_crossings(by_id["22"]):
        fail("обратный переход + -> - ошибочно посчитан (22)")
    if mfm._flip_crossings(by_id["25"]) != [2]:
        fail("переход через проверку без линии не найден (25)")
    # сборка сообщения за 07.11 (только матч 20)
    msgs7 = mfm.build_daily_digest_messages(
        _dt(2026, 11, 7).date(), [(by_id["20"], [2])],
        mfm._load_results(digest_results))
    if len(msgs7) != 1:
        fail("за 07.11 должно быть одно сообщение, а не {}".format(len(msgs7)))
    else:
        t7 = msgs7[0]
        if "игровой день 07.11.2026" not in t7 or "Матчей с переходом: 1" not in t7:
            fail("нет шапки сводки за 07.11")
        if "1. ЧИКАГО БУЛЛЗ – ИНДИАНА ПЭЙСЕРС" not in t7:
            fail("в сводке нет карточки Чикаго")
        if "🔄  06 ноя 23:00   [+1.5 (1.85) / -1.5 (1.94)]" not in t7:
            fail("строка перехода не помечена 🔄")
        if "🔴  06 ноя 21:30   [-1.5 (1.95) / +1.5 (1.85)]" not in t7:
            fail("обычный сдвиг не помечен 🔴")
        if "🔴  07 ноя 02:30   [+2.5 (1.87) / -2.5 (1.92)]" not in t7:
            fail("сдвиг после перехода не помечен 🔴")
        if "07 ноя 01:00   [+1.5 (1.90) / -1.5 (1.90)]" not in t7:
            fail("строка с движением кэфов потеряна из карточки")
        if "✅  Итоговый счёт: 108:107" not in t7:
            fail("в карточке нет итогового счёта")
        if "ШАРЛОТТ" in t7 or "МИЛУОКИ" in t7:
            fail("в сводку попала игра без перехода через ноль")
        if len(t7) > 4096:
            fail("сообщение длиннее лимита Telegram")
    # разбивка длинных сводов на части
    parts = mfm._pack_digest_messages("Шапка", ["к" * 150, "а" * 150], limit=200)
    if len(parts) < 2 or any(len(p) > 200 for p in parts):
        fail("длинные карточки не разбиты по лимиту: {} частей".format(len(parts)))
    if "часть 1/" not in parts[0]:
        fail("нет пометки «часть i/N» при разбивке")
    # отправка сводки: подменяем Telegram на фейковый
    sent_messages = []

    def _fake_send(token, chat, text, timeout=15):
        sent_messages.append(text)
        return True, None

    _orig_send = mfm.send_telegram
    mfm.send_telegram = _fake_send
    try:
        st = {}
        # 07.11 11:00 — готовы вчерашний день (06.11) и сегодняшний (07.11);
        # день 05.11 старше «вчера» — отмечается пропущенным без отправки
        n = mfm.maybe_send_daily_digest(tmpdir, digest_csv, digest_results, st,
                                        token="T", chat="C",
                                        now=_dt(2026, 11, 7, 11, 0))
        if n != 2:
            fail("07.11 11:00 должно уйти 2 сообщения (06.11 и 07.11), ушло {}".format(n))
        dsend = st.get("tg_daily_sent", {})
        if dsend.get("2026-11-05") != "пропущено (старая история)":
            fail("день 05.11 не отмечен как пропущенный")
        if "2026-11-06" not in dsend or "2026-11-07" not in dsend:
            fail("дни 06.11/07.11 не отмечены как отправленные")
        if not any("ЧИКАГО" in t for t in sent_messages):
            fail("нет сообщения с карточкой Чикаго")
        if not any("ЮТА" in t for t in sent_messages):
            fail("нет сообщения за вчерашний день (Юта - Денвер)")
        # повтор в тот же день — ничего не должно уйти
        sent_messages.clear()
        n = mfm.maybe_send_daily_digest(tmpdir, digest_csv, digest_results, st,
                                        token="T", chat="C",
                                        now=_dt(2026, 11, 7, 11, 30))
        if n or sent_messages:
            fail("отправленные дни повторно не шлются")
        # 08.11 11:00 — счёт матча 23 ещё ищется: сводка ждёт
        n = mfm.maybe_send_daily_digest(tmpdir, digest_csv, digest_results, st,
                                        token="T", chat="C",
                                        now=_dt(2026, 11, 8, 11, 0))
        if n or sent_messages:
            fail("сводка за 08.11 ушла до того, как найден счёт")
        if "2026-11-08" in st.get("tg_daily_sent", {}):
            fail("день 08.11 отмечен отправленным преждевременно")
        # 09.11 02:00 — счёт так и не найден, дедлайн прошёл: уходит без ✅
        n = mfm.maybe_send_daily_digest(tmpdir, digest_csv, digest_results, st,
                                        token="T", chat="C",
                                        now=_dt(2026, 11, 9, 2, 0))
        if n != 1:
            fail("после дедлайна сводка за 08.11 должна уйти, ушло {}".format(n))
        if sent_messages and "Итоговый счёт" in sent_messages[-1]:
            fail("несуществующий счёт не должен показываться")
        if not sent_messages or "ХЬЮСТОН" not in sent_messages[-1]:
            fail("в сводке за 08.11 нет карточки Хьюстона")
        # 10.11 01:00 — день 09.11 без переходов отмечается; день 10.11 ещё идёт
        sent_messages.clear()
        n = mfm.maybe_send_daily_digest(tmpdir, digest_csv, digest_results, st,
                                        token="T", chat="C",
                                        now=_dt(2026, 11, 10, 1, 0))
        if n or sent_messages:
            fail("за 09.11/10.11 ничего не должно отправляться")
        if st.get("tg_daily_sent", {}).get("2026-11-09") != "нет переходов":
            fail("день 09.11 не отмечен «нет переходов»")
        if "2026-11-10" in st.get("tg_daily_sent", {}):
            fail("день 10.11 отмечен преждевременно (матчи ещё идут)")
    finally:
        mfm.send_telegram = _orig_send

    # отключение дневной сводки переменной TG_DAILY=0
    os.environ["TG_DAILY"] = "0"
    try:
        mfm.send_telegram = _fake_send
        try:
            st_off = {}
            sent_messages.clear()
            n = mfm.maybe_send_daily_digest(tmpdir, digest_csv, digest_results,
                                            st_off, token="T", chat="C",
                                            now=_dt(2026, 11, 7, 11, 0))
            if n or sent_messages:
                fail("при TG_DAILY=0 сводка не должна отправляться")
            if st_off.get("tg_daily_sent"):
                fail("при TG_DAILY=0 дни не должны отмечаться отправленными")
        finally:
            mfm.send_telegram = _orig_send
    finally:
        del os.environ["TG_DAILY"]

    # ---- Напоминание за 30 минут до игры (фора минус -> плюс) ----
    # матч 20 из digest_csv: Чикаго - Индиана, старт 07.11 03:00,
    # переход -1.5 -> +1.5 в проверке 06.11 23:00
    rem_state = {
        "20": ["+2.5", "1.87", "-2.5", "1.92", "07.11.2026 02:31:05"],
        "flip_reminders": {
            "20": {"match": "Чикаго Буллз - Индиана Пэйсерс",
                   "start": "2026-11-07 03:00",
                   "added": "06.11.2026 23:00:05",
                   "flip_ts": "06.11.2026 23:00:05",
                   "fora_from": "-1.5", "fora_to": "+1.5"},
        },
    }
    rem_state_path = os.path.join(tmpdir, "rem_state.json")
    mfm.send_telegram = _fake_send
    try:
        # окно «за 30 минут» ещё не открылось (02:00 < 03:00 - 30 мин)
        sent_messages.clear()
        n = mfm.maybe_send_flip_reminders(
            tmpdir, digest_csv, rem_state, rem_state_path,
            token="T", chat="C", now=_dt(2026, 11, 7, 2, 0))
        if n or sent_messages:
            fail("напоминание ушло раньше чем за 30 минут до начала")
        if rem_state["flip_reminders"]["20"].get("sent"):
            fail("напоминание ошибочно отмечено отправленным (окно не открыто)")
        # ровно за 30 минут — уже пора; карточка без итогового счёта
        n = mfm.maybe_send_flip_reminders(
            tmpdir, digest_csv, rem_state, rem_state_path,
            token="T", chat="C", now=_dt(2026, 11, 7, 2, 30))
        if n != 1 or not sent_messages:
            fail("напоминание за 30 минут до начала не отправлено")
        else:
            t = sent_messages[0]
            if "до начала игры 30 минут" not in t:
                fail("в напоминании нет остатка времени до начала")
            if "Чикаго Буллз - Индиана Пэйсерс" not in t:
                fail("в напоминании нет названия матча")
            if "фора 1: -1.5 → +1.5" not in t:
                fail("в напоминании нет смены форы минус -> плюс")
            if "🔄  06 ноя 23:00   [+1.5 (1.85) / -1.5 (1.94)]" not in t:
                fail("строка перехода в карточке не помечена 🔄")
            if "🔴  06 ноя 21:30" not in t or "🔴  07 ноя 02:30" not in t:
                fail("в карточке напоминания нет обычных сдвигов 🔴")
            if "1. ЧИКАГО БУЛЛЗ – ИНДИАНА ПЭЙСЕРС" not in t:
                fail("в карточке нет шапки матча")
            if "Итоговый счёт" in t:
                fail("в напоминании не должно быть итогового счёта (матч не сыгран)")
            if len(t) > 4096:
                fail("напоминание длиннее лимита Telegram")
        if rem_state["flip_reminders"]["20"].get("sent") != "07.11.2026 02:30:00":
            fail("отправленное напоминание не отмечено в state: {}".format(
                rem_state["flip_reminders"]["20"].get("sent")))
        # повторно — уже не шлётся
        sent_messages.clear()
        n = mfm.maybe_send_flip_reminders(
            tmpdir, digest_csv, rem_state, rem_state_path,
            token="T", chat="C", now=_dt(2026, 11, 7, 2, 33))
        if n or sent_messages:
            fail("отправленное напоминание повторилось")
        # фора вернулась на минус — напоминание отменяется без отправки
        rem_state2 = {
            "21": ["-5.5", "1.88", "+5.5", "1.92", "07.11.2026 03:31:05"],
            "flip_reminders": {
                "21": {"match": "Шарлотт Хорнетс - Бруклин Нетс",
                       "start": "2026-11-07 04:00",
                       "added": "06.11.2026 22:00:05",
                       "flip_ts": "06.11.2026 22:00:05",
                       "fora_from": "-6.5", "fora_to": "-5.5"},
            },
        }
        sent_messages.clear()
        n = mfm.maybe_send_flip_reminders(
            tmpdir, digest_csv, rem_state2, os.path.join(tmpdir, "rem2.json"),
            token="T", chat="C", now=_dt(2026, 11, 7, 3, 31))
        if n or sent_messages:
            fail("напоминание не отменено при возврате форы на минус")
        if "отменено" not in rem_state2["flip_reminders"]["21"].get("skip", ""):
            fail("отмена не отмечена в state")
        tglog = open(os.path.join(tmpdir, "tg_log.txt"), encoding="utf-8").read()
        if "отменено: фора вернулась на минус" not in tglog:
            fail("причина отмены не записана в tg_log.txt")
        # матч начался меньше 2,5 ч назад — уходит с пометкой «уже начался»
        rem_state4 = {
            "20": ["+2.5", "1.87", "-2.5", "1.92", "07.11.2026 03:10:05"],
            "flip_reminders": {
                "20": {"match": "Чикаго Буллз - Индиана Пэйсерс",
                       "start": "2026-11-07 03:00",
                       "added": "06.11.2026 23:00:05",
                       "flip_ts": "06.11.2026 23:00:05",
                       "fora_from": "-1.5", "fora_to": "+1.5"},
            },
        }
        sent_messages.clear()
        n = mfm.maybe_send_flip_reminders(
            tmpdir, digest_csv, rem_state4, os.path.join(tmpdir, "rem4.json"),
            token="T", chat="C", now=_dt(2026, 11, 7, 3, 10))
        if n != 1 or not any("матч уже начался" in t for t in sent_messages):
            fail("начавшемуся матчу не ушло напоминание с пометкой")
        # матч завершился — напоминание пропускается
        rem_state3 = {
            "flip_reminders": {
                "20": {"match": "Чикаго Буллз - Индиана Пэйсерс",
                       "start": "2026-11-07 03:00",
                       "added": "06.11.2026 23:00:05",
                       "fora_from": "-1.5", "fora_to": "+1.5"},
            },
        }
        sent_messages.clear()
        n = mfm.maybe_send_flip_reminders(
            tmpdir, digest_csv, rem_state3, os.path.join(tmpdir, "rem3.json"),
            token="T", chat="C", now=_dt(2026, 11, 7, 8, 0))
        if n or sent_messages:
            fail("напоминание ушло спустя часы после начала матча")
        if "пропущено" not in rem_state3["flip_reminders"]["20"].get("skip", ""):
            fail("пропуск не отмечен в state")
        # history.csv недоступен — короткая карточка всё равно уходит
        rem_state5 = {
            "flip_reminders": {
                "20": {"match": "Чикаго Буллз - Индиана Пэйсерс",
                       "start": "2026-11-07 03:00",
                       "added": "06.11.2026 23:00:05",
                       "flip_ts": "06.11.2026 23:00:05",
                       "fora_from": "-1.5", "fora_to": "+1.5"},
            },
        }
        sent_messages.clear()
        n = mfm.maybe_send_flip_reminders(
            tmpdir, os.path.join(tmpdir, "нет_такого_файла.csv"),
            rem_state5, os.path.join(tmpdir, "rem5.json"),
            token="T", chat="C", now=_dt(2026, 11, 7, 2, 30))
        if n != 1 or not any("ЧИКАГО БУЛЛЗ – ИНДИАНА ПЭЙСЕРС" in t
                             for t in sent_messages):
            fail("без history.csv напоминание должно уходить короткой карточкой")
        # без токена/чата — ничего не уходит
        sent_messages.clear()
        n = mfm.maybe_send_flip_reminders(
            tmpdir, digest_csv, rem_state5, os.path.join(tmpdir, "rem5b.json"),
            token="", chat="", now=_dt(2026, 11, 7, 2, 30))
        if n or sent_messages:
            fail("без TG_TOKEN/TG_CHAT напоминание не должно отправляться")
        # просроченные записи удаляются из state
        rem_state6 = {"flip_reminders": {
            "old": {"match": "Старый матч", "start": "2026-11-01 03:00",
                    "fora_from": "-1.5", "fora_to": "+1.5"}}}
        mfm.maybe_send_flip_reminders(
            tmpdir, digest_csv, rem_state6, os.path.join(tmpdir, "rem6.json"),
            token="T", chat="C", now=_dt(2026, 11, 7, 2, 0))
        if rem_state6.get("flip_reminders"):
            fail("просроченные записи напоминаний не удалены")
    finally:
        mfm.send_telegram = _orig_send

    # регистрация: игра ещё не началась -> запись создана
    rem = {}
    ev = {"id": "30", "match": "Юта Джаз - Денвер Наггетс", "start": "03:00",
          "f1": "+1.5", "k1": "1.85", "f2": "-1.5", "k2": "1.95"}
    mfm.register_flip_reminder(rem, ev, ["-1.5", "1.95", "+1.5", "1.85"],
                               _dt(2026, 11, 7, 22, 0), "07.11.2026 22:00:05")
    if "30" not in rem:
        fail("напоминание не зарегистрировано")
    else:
        if rem["30"]["start"] != "2026-11-08 03:00":
            fail("регистрация: неверное время начала (03:00 на следующий день): {}".format(
                rem["30"]["start"]))
        if rem["30"]["fora_from"] != "-1.5" or rem["30"]["fora_to"] != "+1.5":
            fail("регистрация: не сохранена смена форы")
        # повторная регистрация не сбрасывает отметку об отправке
        rem["30"]["sent"] = "07.11.2026 22:00:05"
        mfm.register_flip_reminder(rem, ev, ["-1.5", "1.95", "+1.5", "1.85"],
                                   _dt(2026, 11, 7, 23, 0), "07.11.2026 23:00:05")
        if rem["30"].get("sent") != "07.11.2026 22:00:05":
            fail("повторная регистрация сбросила отметку об отправке")
    # матч уже начался -> не регистрируется
    rem.clear()
    ev_started = dict(ev, start="08 ноя 03:00")
    mfm.register_flip_reminder(rem, ev_started, ["-1.5"],
                               _dt(2026, 11, 8, 3, 30), "08.11.2026 03:30:05")
    if rem:
        fail("начавшийся матч не должен регистрироваться для напоминания")
    # время начала неизвестно -> не регистрируется
    rem.clear()
    mfm.register_flip_reminder(rem, dict(ev, start=""), ["-1.5"],
                               _dt(2026, 11, 7, 22, 0), "x")
    if rem:
        fail("матч без времени начала не должен регистрироваться")
    # отключение переменной TG_FLIP_REMIND=0
    os.environ["TG_FLIP_REMIND"] = "0"
    try:
        mfm.register_flip_reminder(rem, ev, ["-1.5"],
                                   _dt(2026, 11, 7, 22, 0), "x")
        if rem:
            fail("при TG_FLIP_REMIND=0 напоминания не должны регистрироваться")
        st_off = {"flip_reminders": {
            "20": {"match": "Чикаго Буллз - Индиана Пэйсерс",
                   "start": "2026-11-07 03:00",
                   "fora_from": "-1.5", "fora_to": "+1.5"}}}
        mfm.send_telegram = _fake_send
        try:
            sent_messages.clear()
            n = mfm.maybe_send_flip_reminders(
                tmpdir, digest_csv, st_off, os.path.join(tmpdir, "rem_off.json"),
                token="T", chat="C", now=_dt(2026, 11, 7, 2, 30))
            if n or sent_messages:
                fail("при TG_FLIP_REMIND=0 напоминания не должны отправляться")
        finally:
            mfm.send_telegram = _orig_send
    finally:
        del os.environ["TG_FLIP_REMIND"]
    # ---- Резервная копия state.json (защита от повреждения) ----
    st_path = os.path.join(tmpdir, "state.json")
    mfm.save_state(st_path, {"a": 1})
    if mfm.load_state(st_path) != {"a": 1}:
        fail("save/load state: обычный кругооборот сломан")
    mfm.save_state(st_path, {"a": 2})
    # прежняя валидная версия становится резервной копией .bak
    if mfm.load_state(st_path + ".bak") != {"a": 1}:
        fail("прежняя версия state.json не стала резервной копией")
    # повреждённый state.json (маркеры git-конфликта) -> восстановление из .bak
    with open(st_path, "w", encoding="utf-8") as f:
        f.write('{"a": 3,\n<<<<<<< HEAD\n"x": 1\n=======\n"y": 2')
    if mfm.load_state(st_path) != {"a": 1}:
        fail("повреждённый state.json не восстановился из резервной копии")
    # сохранение поверх повреждённого файла лечит его и не трогает .bak
    mfm.save_state(st_path, {"a": 3})
    if mfm.load_state(st_path) != {"a": 3}:
        fail("state.json не вылечился после повреждения")
    if mfm.load_state(st_path + ".bak") != {"a": 1}:
        fail(".bak испорчен при сохранении поверх повреждённого файла")
    # повреждённый файл без копии -> чистое состояние
    p2 = os.path.join(tmpdir, "state2.json")
    with open(p2, "w", encoding="utf-8") as f:
        f.write("мусор вместо json")
    if mfm.load_state(p2) != {}:
        fail("повреждённый state без .bak должен давать пустое состояние")
    # нет ни файла, ни копии -> пустое состояние
    if mfm.load_state(os.path.join(tmpdir, "нет_такого.json")) != {}:
        fail("без файлов state должен быть пустым")

    # склоне­ние минут в заголовке
    if mfm._mins_plural(29) != "29 минут" or mfm._mins_plural(31) != "31 минуту" \
            or mfm._mins_plural(2) != "2 минуты":
        fail("неверное склонение минут: {} / {} / {}".format(
            mfm._mins_plural(29), mfm._mins_plural(31), mfm._mins_plural(2)))

    ok = nonlocal_ok[0]
    print("OK" if ok else "ЕСТЬ ОШИБКИ")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
