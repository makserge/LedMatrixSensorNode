"""Plain words for what the learner does (0.8.0), in English and Russian. Pure functions: no clock, no file, no thread.

The input is a *facts* dict: ``core`` (``Learner.explain_view()``) and what only the shell knows (``ExplainLayer.facts``). The
output is text for the status page (``webpage``) and for the four text sensors (``explain_layer``). Four questions, in this
order: what is it doing now, what should I do next, what has it learned and from what, why did a zone (and so a light) react
or not.

Rules: a sentence says what happened and, if the user can do something, what; button and entity names are quoted exactly as
Home Assistant shows them (they are English in both languages); a person who is not visible is 'not visible', never 'gone'.
"""
from __future__ import annotations

from typing import Callable, Optional

from .review_p5 import item_text_p5

LANGS = ("en", "ru")
STATE_MAX = 255
# the daily thresholds of a suspicious zone, equal to ``ha-addon/autotest/thresholds.py`` (a test compares them)
GHOST_MIN_PERIODS = 60
GHOST_SHORT_SHARE = 0.70
GHOST_MAX_OCC_H = 1.0
FLIPS_PER_OCC_HOUR_MAX = 24.0
FLIPS_MIN_OCC_H = 0.5

_T = {
    # ---- now
    "node_offline": ("The LED matrix node is offline, so nothing is seen. The zones are unavailable and the lights stay as they are.",
                     "Узел со светодиодной матрицей не в сети, поэтому ничего не видно. Зоны недоступны, свет остаётся как есть."),
    "radar_off": ("The radar is switched off (night schedule or by hand). The zones are unavailable, the lights stay as they are, "
                  "nothing is learned meanwhile.",
                  "Радар выключен (ночное расписание или вручную). Зоны недоступны, свет остаётся как есть, обучение стоит."),
    "warmup": ("The radar was just switched on and is warming up. The zones start in a few seconds.",
               "Радар только что включился и прогревается. Зоны заработают через несколько секунд."),
    "no_frames": ("No data comes from the radar, although it should be on. The zones are unavailable.",
                  "Радар должен работать, но данные от него не приходят. Зоны недоступны."),
    "starting": ("Starting: waiting for the first data from the radar.",
                 "Запускается: ждёт первых данных от радара."),
    "learn_first": ("Collecting where people stay: night {n} of {need}. {zones}",
                    "Собирает данные, где люди задерживаются: ночь {n} из {need}. {zones}"),
    "learn_on": ("Watching and learning. {zones}", "Наблюдает и продолжает учиться. {zones}"),
    "paused": ("Learning is paused ('Guests present - pause learning'). {zones}",
               "Обучение на паузе («Guests present - pause learning»). {zones}"),
    "zones_none": ("There are no zones yet, so it controls nothing.", "Зон пока нет, поэтому оно ничем не управляет."),
    "zones_some": ("Zones working: {n}, occupied now: {occ}.", "Работает зон: {n}, занято сейчас: {occ}."),
    "zones_map": ("Zones on your map: {n}, occupied now: {occ}.", "Зон на вашей карте: {n}, занято сейчас: {occ}."),
    "seen_0": ("Nobody is visible to the radar right now. It also loses people who sit or lie very still.",
               "Прямо сейчас радар никого не видит. Тех, кто сидит или лежит неподвижно, он тоже теряет."),
    "seen_n": ("Visible to the radar right now: {n}.", "Радар сейчас видит людей: {n}."),
    # ---- next steps
    "do_node": ("Check that the LED matrix node has power and Wi-Fi.", "Проверьте питание и Wi-Fi узла со светодиодной матрицей."),
    "do_radar_off": ("Nothing to do if this is the night schedule: the radar comes back by itself. Otherwise switch it on on the "
                     "node's device in Home Assistant.",
                     "Если это ночное расписание, делать ничего не нужно: радар включится сам. Иначе включите его на устройстве "
                     "узла в Home Assistant."),
    "do_wait": ("Nothing: wait a few seconds.", "Ничего: подождите несколько секунд."),
    "do_no_frames": ("Check the node: is it online, and is 'Node topic prefix' in the app options the same as on the node?",
                     "Проверьте узел: в сети ли он и совпадает ли «Node topic prefix» в настройках приложения с префиксом узла."),
    "do_answer": ("Answer the question on the device 'Radar zone review': choose it in 'Review item', then press Approve, Rename, "
                  "Reject or Later. Questions waiting: {n}.",
                  "Ответьте на вопрос на устройстве «Radar zone review»: выберите его в «Review item» и нажмите Approve, Rename, "
                  "Reject или Later. Ждут ответа: {n}."),
    "do_ghost": ("Check the zone '{name}': today it switched on {n} times, almost always for a few seconds. That is typical of a "
                 "reflection, not a person. If nobody stays there, remove it: {remove}",
                 "Проверьте зону «{name}»: включений за сегодня {n}, почти все на несколько секунд. Так ведёт себя "
                 "отражение, а не человек. Если там никто не бывает, удалите её: {remove}"),
    "do_flicker": ("The zone '{name}' flickers today ({n} quick off-on changes). A longer 'clear delay' on the zone's device helps.",
                   "Зона «{name}» сегодня мигает (быстрых выключений и включений: {n}). Помогает увеличить «clear delay» на "
                   "устройстве зоны."),
    "how_remove": ("device 'Radar zone review', 'Advanced item' = Remove, then 'Apply advanced'.",
                   "устройство «Radar zone review», в «Advanced item» выберите Remove, затем нажмите «Apply advanced»."),
    "do_map": ("Open 'Presence Map' in the side panel, choose a picture of your home, draw the zones and give them actions.",
               "Откройте «Presence Map» в боковой панели, выберите картинку плана, нарисуйте зоны и назначьте им действия."),
    "do_mark": ("Do not want to wait? Sit or stand at the place for {s} s, keep moving a little, type a name in 'Spot name' and press "
                "'Mark spot here'. The zone works at once.",
                "Не хотите ждать? Посидите или постойте на нужном месте {s} с, слегка двигаясь, впишите имя в «Spot name» и нажмите "
                "«Mark spot here». Зона заработает сразу."),
    "do_blueprint": ("Zones do not switch lights by themselves: each needs an automation from the blueprint 'Radar zone learner - spot "
                     "occupied -> light/scene'.",
                     "Сами зоны свет не включают: для каждой нужна автоматизация из шаблона «Radar zone learner - spot occupied -> "
                     "light/scene»."),
    "do_nothing_until": ("Nothing for now. The first questions about places it found come from {date} on.",
                         "Пока ничего. Первые вопросы о найденных местах появятся начиная с {date}."),
    "do_nothing": ("Nothing: no question is waiting. It asks when it finds a new place or when something has moved.",
                   "Ничего: вопросов нет. Оно спросит, когда найдёт новое место или когда что-то сдвинется."),
    # ---- zones
    "unnamed": ("Marked spot", "Отмеченное место"),
    "z_na": ("Not evaluated now: the radar gives no usable data. A light keeps its state.",
             "Сейчас не оценивается: нет данных радара. Свет остаётся как есть."),
    "z_on": ("On: somebody is seen inside, for {t} already.", "Занята: внутри видно человека, уже {t}."),
    "z_held": ("On, although nobody is visible: the radar lost the person {lost} ago (normal for people who keep still). Switches off "
               "in {left} if nobody appears.",
               "Занята, хотя никого не видно: радар потерял человека {lost} назад (обычное дело, если сидеть неподвижно). "
               "Выключится через {left}, если никто не появится."),
    "z_held_door": ("On for {left} more: the person was last seen walking out through the door.",
                    "Занята ещё {left}: человека последний раз видели выходящим через дверь."),
    "z_held_wait": ("On; the data from the radar are interrupted, so the countdown stands still.",
                    "Занята; данные радара прервались, поэтому отсчёт остановлен."),
    "z_off": ("Off.", "Свободна."),
    "z_off_never": ("Off: nobody has been counted in it since the app started.",
                    "Свободна: с запуска приложения в ней никого не засчитали."),
    "z_off_last": ("Off since {at}: {why}.", "Свободна с {at}: {why}."),
    "z_off_reset": ("Off. At {at} the data from the radar stopped while the zone was occupied, so it was reset; nobody has been counted "
                    "in it since. A light that was on then may still be on: switch it off by hand, or it goes off after the next visit.",
                    "Свободна. В {at} данные радара прервались, когда зона была занята, поэтому она сброшена; с тех пор в ней никого не "
                    "засчитали. Свет, который тогда горел, мог остаться включённым: выключите его вручную, иначе он погаснет только "
                    "после следующего захода."),
    "why_edge": ("the person was seen leaving it", "видно было, как человек вышел"),
    "why_hold": ("nobody was seen in it for {delay}", "в ней никого не было видно {delay}"),
    "why_door": ("the person walked out through the door", "человек вышел через дверь"),
    "why_early": ("the second presence sensor (LD2412) saw the room empty", "второй датчик присутствия (LD2412) увидел пустую комнату"),
    "miss_fast": ("At {at} somebody passed it but was too fast to count (it ignores {v} m/s and more, so that walking past does not "
                  "switch a light).",
                  "В {at} кто-то прошёл через неё, но слишком быстро (движение от {v} м/с не засчитывается, чтобы свет не включался "
                  "у проходящих мимо)."),
    "miss_brief": ("At {at} somebody was glimpsed at it, but fewer than {k} times: too little to count.",
                   "В {at} кто-то в ней мелькнул, но радар увидел его меньше {k} раз: этого мало, чтобы засчитать."),
    "o_mark": ("You marked it yourself on {date} with 'Mark spot here'.", "Вы отметили её сами {date} кнопкой «Mark spot here»."),
    "o_learned": ("Found by itself (stays: {n}, days: {days}, usually about {med} each). You approved it on {date}.",
                  "Найдена автоматически (остановок: {n}, дней: {days}, обычно примерно по {med}). Вы подтвердили её {date}."),
    "o_approved": ("Found by itself; you approved it on {date}.", "Найдена автоматически; вы подтвердили её {date}."),
    "d_manual": ("Switches off {t} after the last sighting (you set this).", "Выключается через {t} после того, как человека видели "
                                                                            "последний раз (задано вами)."),
    "d_learned": ("Switches off {t} after the last sighting (learned from how long the radar loses people here).",
                  "Выключается через {t} после того, как человека видели последний раз (выучено по тому, насколько радар здесь теряет людей)."),
    "d_default": ("Switches off {t} after the last sighting (starting value; it learns its own after 10 times the radar lost and found "
                  "somebody here).",
                  "Выключается через {t} после того, как человека видели последний раз (начальное значение; своё выучит, когда радар "
                  "10 раз потеряет и снова найдёт здесь человека)."),
    # ---- watched places
    "w_head": ("{pos}. Stays seen: {n}, days: {days}.", "{pos}. Замечено остановок: {n}, дней: {days}."),
    "w_days": ("seen on {have} of {need} days", "замечено в {have} из {need} нужных дней"),
    "w_nights": ("confirmed on {have} of {need} nights in a row", "подтверждено {have} из {need} ночей подряд"),
    "w_stays": ("{have} of {need} stays", "{have} из {need} нужных остановок"),
    "w_minutes": ("{have} of {need} minutes in total", "{have} из {need} минут в сумме"),
    "w_spread": ("the stays are too scattered to be one place", "остановки слишком разбросаны для одного места"),
    "w_ghost": ("the second sensor saw nobody then: probably a reflection", "второй датчик тогда никого не видел: вероятно, отражение"),
    "w_mirror": ("appears only together with another place: probably its reflection", "появляется только вместе с другим местом: "
                                                                                    "вероятно, его отражение"),
    "w_rejected": ("you rejected this place", "вы отклонили это место"),
    "w_moved": ("new stays since you approved moving the zone away from here (at least {need}, on {have} or more days)",
                "новых остановок с тех пор, как вы подтвердили перенос зоны отсюда (не меньше {need}, дней: от {have})"),
    "w_retired": ("new stays since you approved removing the unused zone here (at least {need}, on {have} or more days)",
                  "новых остановок с тех пор, как вы подтвердили удаление неиспользуемой зоны здесь (не меньше {need}, дней: от {have})"),
    "w_confidence": ("confidence {have} % of {need} %", "уверенность {have} % из {need} %"),
    "w_missing": ("Still missing: {what}.", "Не хватает: {what}."),
    "w_ready": ("Will be looked at again tonight.", "Проверит ещё раз этой ночью."),
    # ---- journal and last action
    "j_on": ("'{name}' switched on: somebody came in.", "«{name}» включилась: кто-то вошёл."),
    "j_off": ("'{name}' switched off: {why}.", "«{name}» выключилась: {why}."),
    "j_reset": ("'{name}' was reset: the data from the radar stopped while it was occupied. Its light may have stayed on.",
                "«{name}» сброшена: данные радара прервались, когда она была занята. Её свет мог остаться включённым."),
    "j_miss_fast": ("'{name}' did not switch on: somebody walked past too fast.", "«{name}» не включилась: кто-то прошёл мимо слишком быстро."),
    "j_miss_brief": ("'{name}' did not switch on: somebody was glimpsed too briefly.",
                     "«{name}» не включилась: кто-то мелькнул слишком коротко."),
    "j_radar_live": ("The radar works again.", "Радар снова работает."),
    "a_none": ("Nothing pressed since the app started.", "С запуска приложения ничего не нажимали."),
    "a_mark_ok": ("Marked '{name}'. The zone works from now on.", "Отмечено: «{name}». Зона уже работает."),
    "a_mark_bed": ("Marked '{name}' as the bed. The zone works from now on.", "Отмечено как кровать: «{name}». Зона уже работает."),
    "a_mark_same": ("This spot is marked already ('{name}'); nothing changed.", "Это место уже отмечено («{name}»); ничего не изменилось."),
    "a_mark_twice": (" Another mark has this name too: if you moved the spot, remove the old one. For the bed, 'Spot name' must be Bed.",
                     " Такое имя есть и у другой отметки: если место переехало, удалите старую. Для кровати нужно имя «Кровать»."),
    "a_mark_recent": (" The radar had lost you {s} s before the press, so the mark is where it saw you last: check it on the map.",
                      " Радар потерял вас за {s} с до нажатия, поэтому отметка стоит там, где он видел вас последний раз: проверьте на карте."),
    "a_no_stay": ("Not marked: the radar did not see anybody staying long enough. Stay at the place for {s} s, move your hands a "
                  "little and press again.",
                  "Не отмечено: радар не увидел, чтобы кто-то задержался. Побудьте на месте {s} с, слегка двигая руками, и нажмите ещё раз."),
    "a_no_stay_run": (" Longest it saw you in one place: {t}.", " Дольше всего на одном месте он видел вас {t}."),
    "a_several_stays": ("Not marked: several people are staying in view, so it cannot tell which place you mean. Try alone in the room.",
                        "Не отмечено: в поле зрения задержалось несколько человек, непонятно, какое место имеется в виду. Попробуйте одни."),
    "a_not_observing": ("Not marked: the radar is not working right now.", "Не отмечено: радар сейчас не работает."),
    "a_too_soon": ("Ignored: this is the second press within a few seconds.", "Пропущено: повторное нажатие в течение нескольких секунд."),
    "a_ok_approve": ("Approve: accepted ({item}).", "Approve: принято ({item})."),
    "a_ok_reject": ("Reject: accepted ({item}).", "Reject: принято ({item})."),
    "a_ok_later": ("Later: it will ask again another day ({item}).", "Later: спросит снова в другой день ({item})."),
    "a_ok_rename": ("Rename: accepted ({item}).", "Rename: принято ({item})."),
    "a_ok_advanced": ("'Apply advanced': done ({item}).", "«Apply advanced»: выполнено ({item})."),
    "a_ok_forget": ("'Forget rejections': done, rejected places may be suggested again.",
                    "«Forget rejections»: выполнено, отклонённые места могут быть предложены снова."),
    "a_ok_undo": ("Undone ({item}).", "Отменено ({item})."),
    "a_ok": ("{op}: accepted.", "{op}: принято."),
    "a_no": ("{op}: nothing changed, {why}.", "{op}: ничего не изменилось, {why}."),
    "a_no_no_item": ("nothing is selected", "ничего не выбрано"),
    "a_no_no_such_item": ("this question does not exist any more", "такого вопроса больше нет"),
    "a_no_stale": ("the question changed meanwhile, look at it again", "вопрос успел измениться, посмотрите на него ещё раз"),
    "a_no_not_pending": ("this question is not waiting for an answer now", "этот вопрос сейчас не ждёт ответа"),
    "a_no_not_applicable": ("this button does not fit this question", "эта кнопка к этому вопросу не подходит"),
    "a_no_bed": ("the bed cannot be approved here: type Bed in 'Spot name', lie in it and press 'Mark spot here' (Reject = there is no bed in view)",
                 "кровать так не подтвердить: впишите «Кровать» в «Spot name», лягте в неё и нажмите «Mark spot here» (Reject = кровати в поле зрения нет)"),
    "a_no_name_needed": ("type the name in 'Spot name' first", "сначала впишите имя в «Spot name»"),
    "a_no_zone_limit": ("there are too many zones already, remove one first", "зон уже слишком много, сначала удалите одну"),
    "a_no_times_invalid": ("the start and end times do not make a night window", "время начала и конца не образуют ночное окно"),
    "a_no_zone_busy": ("this zone has another open question, answer that first", "по этой зоне есть другой вопрос, сначала ответьте на него"),
    "a_capture_kept": ("'Debug capture' stays ON while 'Daily export' is ON. Switch 'Daily export' off to stop recording.",
                       "«Debug capture» остаётся включённым, пока включён «Daily export». Чтобы остановить запись, выключите «Daily export»."),
    "a_export_ok": ("Debug data exported to the folder share/radar_zone_learner.",
                    "Отладочные данные скопированы в папку share/radar_zone_learner."),
    "a_export_no": ("Debug data were not exported ({why}).", "Отладочные данные не скопированы ({why})."),
    # ---- questions
    "q_night_window": ("Switch both radars off between {a} and {b}? Nothing is detected during that time. Approve = yes, Reject = no.",
                       "Выключать оба радара с {a} до {b}? В это время ничего не обнаруживается. Approve = да, Reject = нет."),
    "q_bed": ("Where is the bed? Type Bed in 'Spot name', lie in the bed and press 'Mark spot here' once. Reject = there is no bed in view.",
              "Где кровать? Впишите «Кровать» в «Spot name», лягте в неё и один раз нажмите «Mark spot here». Reject = кровати в поле зрения нет."),
    "q_dwell_zone": ("New place {tag}: people stay here ({pos}). Approve = make it a zone, Rename = the same with the name from 'Spot "
                     "name', Reject = not a real place.",
                     "Новое место {tag}: здесь задерживаются ({pos}). Approve = сделать зоной, Rename = то же с именем из «Spot name», "
                     "Reject = это не место."),
    "q_short_task_zone": ("New place {tag}: people stop here for a short time ({pos}). Approve = make it a zone, Rename = the same with the "
                          "name from 'Spot name', Reject = not a real place.",
                          "Новое место {tag}: здесь ненадолго останавливаются ({pos}). Approve = сделать зоной, Rename = то же с именем "
                          "из «Spot name», Reject = это не место."),
    "q_merge_into": ("Place {tag} touches the zone '{name}'. Approve = extend the zone, Rename = make it a separate place, Reject = ignore.",
                     "Место {tag} примыкает к зоне «{name}». Approve = расширить зону, Rename = сделать отдельным местом, Reject = "
                     "не учитывать."),
    "q_modify_zone": ("The zone '{name}' seems to have moved by {d} cm. Approve = move the zone, Rename = keep it and add the new place, "
                      "Reject = leave it.",
                      "Похоже, зона «{name}» сдвинулась на {d} см. Approve = перенести зону, Rename = оставить и добавить новое место, "
                      "Reject = оставить как есть."),
    "q_retire_zone": ("The zone '{name}' has not been used for a long time. Approve = remove it (automations that use it stop working), "
                      "Reject = keep it.",
                      "Зоной «{name}» давно не пользовались. Approve = удалить (автоматизации с ней перестанут работать), Reject = "
                      "оставить."),
    "q_radar_moved": ("The radar seems to have been moved or turned. Approve = learn the maps again (zones are kept and checked), "
                      "Reject = ignore.",
                      "Похоже, радар сдвинули или повернули. Approve = заново собрать карты (зоны останутся и будут проверены), "
                      "Reject = не учитывать."),
}

HOW = {
    "en": (
        ("Where the data come from", "The LD2454 radar on the LED matrix node sends the positions of up to three people several times a "
         "second. The app sees dots on the floor plan, no pictures and no sound. The app sends nothing to the internet."),
        ("How a place becomes a zone", "Two ways. Quick: stay at the place and press 'Mark spot here'; the zone works at once. Automatic: "
         "every night at {night} the app looks where people stayed for a while. A place seen on {days} days and confirmed on {nights} "
         "nights in a row becomes a question, from night {review} on. Only your Approve makes it a zone."),
        ("When a zone switches on", "After the radar has seen the same person at least {k} times inside it. People who walk through at "
         "{v} m/s or faster are ignored, so walking past does not switch the light."),
        ("When a zone switches off", "If the person is seen leaving: within about a second. If the person just disappears: only after the "
         "zone's delay, because the radar loses people who keep still."),
        ("What switches the light", "For a zone you drew on the map: the actions you gave it there. For a zone the app learned: an automation in Home Assistant made from the blueprint. It has its own extra delay (60 s "
         "by default), so the light goes off after the zone's delay plus that delay. When the zone becomes unavailable the light stays "
         "as it is; after a restart of the app or the night pause it can stay on until the next visit."),
    ),
    "ru": (
        ("Откуда данные", "Радар LD2454 на узле со светодиодной матрицей несколько раз в секунду передаёт положение до трёх человек. "
         "Приложение видит только точки на плане комнаты: ни изображения, ни звука. В интернет приложение ничего не отправляет."),
        ("Как место становится зоной", "Есть два способа. Быстрый: побыть на месте и нажать «Mark spot here», зона заработает сразу. "
         "Автоматический: каждую ночь в {night} приложение смотрит, где люди задерживались. Место, замеченное в {days} разных дня и "
         "подтверждённое {nights} ночи подряд, превращается в вопрос (начиная с {review}-й ночи). Зоной его делает только ваш Approve."),
        ("Когда зона включается", "Когда радар не меньше {k} раз увидел в ней одного и того же человека. Тех, кто проходит со скоростью от "
         "{v} м/с, она пропускает, чтобы свет не включался у проходящих мимо."),
        ("Когда зона выключается", "Если видно, что человек вышел, то примерно за секунду. Если человек просто пропал из виду, то только "
         "после задержки зоны: радар теряет тех, кто сидит неподвижно."),
        ("Что включает свет", "Для зоны, нарисованной на карте, те действия, которые вы ей назначили. Для зоны, найденной приложением, автоматизация Home Assistant, созданная из шаблона. У неё своя дополнительная задержка "
         "(по умолчанию 60 с), поэтому свет гаснет через задержку зоны плюс эту задержку. Когда зона недоступна, свет остаётся как есть; "
         "после перезапуска приложения или ночной паузы он может гореть до следующего захода в зону."),
    ),
}


def lang_of(value, default: str = "en") -> str:
    return value if value in LANGS else default


def tr(lang: str, key: str, **kw) -> str:
    text = _T[key][1 if lang == "ru" else 0]
    return text.format(**kw) if kw else text


def dur(seconds, lang: str) -> str:
    """'40 s', '3 min 20 s', '25 min', '2 h 5 min' (seconds are dropped from 10 minutes on)."""
    s = max(0, int(seconds))
    h, m, sec = ("ч", "мин", "с") if lang == "ru" else ("h", "min", "s")
    if s < 60:
        return "%d %s" % (s, sec)
    if s < 600:
        return ("%d %s %d %s" % (s // 60, m, s % 60, sec)) if s % 60 else "%d %s" % (s // 60, m)
    if s < 3600:
        return "%d %s" % (s // 60, m)
    mm = (s % 3600) // 60
    return ("%d %s %d %s" % (s // 3600, h, mm, m)) if mm else "%d %s" % (s // 3600, h)


def position(x_cm: int, y_cm: int, lang: str) -> str:
    if lang != "ru":
        side = "straight ahead" if abs(x_cm) < 5 else "%.1f m to the %s" % (abs(x_cm) / 100.0, "right" if x_cm > 0 else "left")
        return "%s, %.1f m from the radar" % (side, y_cm / 100.0)
    side = "прямо" if abs(x_cm) < 5 else "%.1f м %s" % (abs(x_cm) / 100.0, "вправо" if x_cm > 0 else "влево")
    return "%s, %.1f м от радара" % (side, y_cm / 100.0)


def zone_name(name: str, lang: str) -> str:
    return name.strip() or tr(lang, "unnamed")


def cut(text: str, limit: int = STATE_MAX) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


# ---------------------------------------------------------------- what is it doing
def phase(facts: dict) -> str:
    """One word for the situation: node_offline, radar_off, warmup, no_frames, starting, paused, learn_first or learn_on."""
    core, src = facts["core"], facts["source"]
    if core["node_online"] is False:
        return "node_offline"
    if src == "radar_off":
        return "radar_off"
    if core["state"] == "starting":
        return "starting"
    if src == "warmup":
        return "warmup"
    if core["state"] != "learning":
        return "no_frames"
    if core["paused"]:
        return "paused"
    return "learn_first" if core["nights"] < core["review_nights"] else "learn_on"


def now_text(facts: dict, lang: str) -> str:
    core, ph = facts["core"], phase(facts)
    if ph not in ("learn_first", "learn_on", "paused"):
        return tr(lang, ph)
    zones = [z for z in core["zones"] if z["state"] is not None]
    n = len(zones)
    zt = tr(lang, "zones_some", n=n, occ=sum(1 for z in zones if z["state"]["occ"])) if n else ""
    drawn = facts.get("map_zones") or ()
    if drawn:
        zt = (zt + " " + tr(lang, "zones_map", n=len(drawn), occ=sum(1 for z in drawn if z["occupied"]))).strip()
    zt = zt or tr(lang, "zones_none")
    return tr(lang, ph, n=core["nights"], need=core["review_nights"], zones=zt)


def seen_text(facts: dict, lang: str) -> str:
    n = len(facts["core"]["live"])
    if phase(facts) not in ("learn_first", "learn_on", "paused"):
        return ""
    return tr(lang, "seen_n", n=n) if n else tr(lang, "seen_0")


# ---------------------------------------------------------------- what to do next
def suspicious(row: dict) -> Optional[str]:
    """``ghost`` or ``flicker`` from a zone's counters of today, else None (the rules of the daily report)."""
    periods, occ_h = row.get("periods", 0), row.get("occ_s", 0) / 3600.0
    if periods >= GHOST_MIN_PERIODS and row.get("short_periods", 0) >= GHOST_SHORT_SHARE * periods and occ_h < GHOST_MAX_OCC_H:
        return "ghost"
    if row.get("flips", 0) / max(occ_h, FLIPS_MIN_OCC_H) > FLIPS_PER_OCC_HOUR_MAX:
        return "flicker"
    return None


def zone_warning(facts: dict, z: dict, lang: str) -> str:
    row = facts["core"]["quality"].get(z["id"]) or {}
    kind = suspicious(row)
    name = zone_name(z["name"], lang)
    if kind == "ghost":
        return tr(lang, "do_ghost", name=name, n=row["periods"], remove=tr(lang, "how_remove"))
    if kind == "flicker":
        return tr(lang, "do_flicker", name=name, n=row["flips"])
    return ""


def next_steps(facts: dict, lang: str) -> list:
    """What the user is expected to do, the most urgent first; never empty."""
    core, ph = facts["core"], phase(facts)
    fault = {"node_offline": "do_node", "radar_off": "do_radar_off", "warmup": "do_wait", "starting": "do_wait",
             "no_frames": "do_no_frames"}.get(ph)
    out = [tr(lang, fault)] if fault else []
    if facts["items"]:
        out.append(tr(lang, "do_answer", n=len(facts["items"]) + facts["more"]))
    out += [w for w in (zone_warning(facts, z, lang) for z in core["zones"]) if w]
    if not core["zones"] and not fault and not facts.get("map_zones"):
        if facts.get("map_zones") is not None:                        # there is an editor and nothing is drawn yet
            out.append(tr(lang, "do_map"))
        out.append(tr(lang, "do_mark", s=core["mark_stay_s"]))
    if not out:
        if core["nights"] < core["review_nights"] and facts.get("review_date"):
            out.append(tr(lang, "do_nothing_until", date=facts["review_date"]))
        else:
            out.append(tr(lang, "do_nothing"))
    return out


def question_text(item: dict, facts: dict, lang: str) -> str:
    """An open question with what each button does. ``item`` is ``{"id", "type", "data"}``."""
    typ, d = item["type"], item["data"]
    if typ == "night_window":
        a, b = d.get("start_min"), d.get("end_min")
        if isinstance(a, int) and isinstance(b, int):
            return tr(lang, "q_night_window", a="%02d:%02d" % (a // 60 % 24, a % 60), b="%02d:%02d" % (b // 60 % 24, b % 60))
    elif typ == "bed_needs_data":
        return tr(lang, "q_bed")
    elif "q_" + typ in _T:
        return tr(lang, "q_" + typ, tag=d.get("tag", "?"), name=zone_name(str(d.get("zname") or ""), lang), d=d.get("shift_cm", 0),
                  pos=position(int(d.get("x_cm") or 0), int(d.get("y_cm") or 0), lang))
    return item.get("text") or item["id"]


def question_of(item, window) -> dict:
    """A plain copy of a ``ReviewItem`` for the facts (the English text of the review device is the fallback)."""
    data = item.data if isinstance(item.data, dict) else {}
    return {"id": item.id, "type": item.type, "data": dict(data), "text": item_text_p5(item, window, False)}


# ---------------------------------------------------------------- zones: why
def leave_reason(via: str, delay_s: int, lang: str) -> str:
    key = {"edge": "why_edge", "door_death": "why_door", "early": "why_early"}.get(via, "why_hold")
    return tr(lang, key, delay=dur(delay_s, lang)) if key == "why_hold" else tr(lang, key)


def zone_reason(z: dict, facts: dict, lang: str, hhmm: Callable[[int], str]) -> str:
    """Why the zone is on, held or off, in one or two sentences."""
    st, core = z["state"], facts["core"]
    if st is None or not st["valid"] or phase(facts) not in ("learn_first", "learn_on", "paused"):
        return tr(lang, "z_na")
    if st["occ"]:
        if st["people"] or st["left_s"] is None:
            return tr(lang, "z_on", t=dur(st["since_s"], lang))
        if st["waiting"]:
            return tr(lang, "z_held_wait")
        if st["door"]:
            return tr(lang, "z_held_door", left=dur(st["left_s"], lang))
        return tr(lang, "z_held", lost=dur(st["lost_s"], lang), left=dur(st["left_s"], lang))
    last, reset_ms = facts["last_leave"].get(z["id"]), st["dropped"]
    if reset_ms is not None and (last is None or reset_ms >= last["ms"]):       # a pause ended the last visit, not a leave
        ended, text = reset_ms, tr(lang, "z_off_reset", at=hhmm(reset_ms))
    elif last:
        ended = last["ms"]
        text = tr(lang, "z_off_last", at=hhmm(ended), why=leave_reason(last["via"], last["delay_s"], lang))
    else:
        ended, text = None, tr(lang, "z_off_never")
    miss = st["missed"]
    if miss is not None and (ended is None or miss[0] > ended):
        text += " " + (tr(lang, "miss_fast", at=hhmm(miss[0]), v="%g" % core["pass_speed_ms"]) if miss[1] == "fast"
                       else tr(lang, "miss_brief", at=hhmm(miss[0]), k=core["enter_k"]))
    return text


def zone_origin(z: dict, lang: str, day: Callable[[int], str]) -> str:
    date = day(z["created_s"] * 1000)
    if z["src"] == "mark":
        return tr(lang, "o_mark", date=date)
    le = z["learned"]
    if not le:
        return tr(lang, "o_approved", date=date)
    return tr(lang, "o_learned", n=le["n"], days=le["days"], med=dur(le["median_s"], lang), date=date)


def zone_delay(z: dict, lang: str) -> str:
    return tr(lang, "d_" + z["delay_src"], t=dur(z["delay_s"], lang))


def watched_text(c: dict, lang: str) -> str:
    head = tr(lang, "w_head", pos=position(c["x_cm"], c["y_cm"], lang), n=c["n"], days=c["days"])
    head = head[:1].upper() + head[1:]
    if not c["missing"]:
        return head + " " + tr(lang, "w_ready")
    return head + " " + tr(lang, "w_missing", what="; ".join(tr(lang, "w_" + what, have=have, need=need)
                                                                if need else tr(lang, "w_" + what)
                                                                for what, have, need in c["missing"]))


# ---------------------------------------------------------------- the journal and the last action
def entry_text(e: dict, lang: str) -> str:
    """A journal entry: ``{"ms", "what", ...}`` (``on``, ``off``, ``reset``, ``miss_fast``, ``miss_brief``, ``phase``, ``action``)."""
    what = e["what"]
    if what == "off":
        return tr(lang, "j_off", name=zone_name(e["name"], lang), why=leave_reason(e["via"], e["delay_s"], lang))
    if what in ("on", "reset", "miss_fast", "miss_brief"):
        return tr(lang, "j_" + what, name=zone_name(e["name"], lang))
    if what == "phase":
        return tr(lang, e["phase"] if e["phase"] in ("node_offline", "radar_off", "warmup", "no_frames") else "j_radar_live")
    return action_text(e, lang)


def action_text(a: Optional[dict], lang: str) -> str:
    """What the last press or answer did, or why it did nothing. ``a``: ``{"act": ..., ...}`` or None."""
    if a is None:
        return tr(lang, "a_none")
    act = a["act"]
    if act == "mark_ok":
        key = "a_mark_same" if a["same"] else ("a_mark_bed" if a["kind"] == "bed" else "a_mark_ok")
        text = tr(lang, key, name=zone_name(a["name"], lang))
        if a.get("twice"):
            text += tr(lang, "a_mark_twice")
        return text + (tr(lang, "a_mark_recent", s=max(1, int(round(a["lost_s"])))) if a["lost_s"] is not None and not a["same"] else "")
    if act == "mark_failed":
        if a["reason"] == "no_stay":
            run = a["best_run_s"]
            return tr(lang, "a_no_stay", s=a["stay_s"]) + (tr(lang, "a_no_stay_run", t=dur(run, lang)) if run and run >= 1 else "")
        return tr(lang, "a_" + a["reason"]) if "a_" + str(a["reason"]) in _T else tr(lang, "a_no_stay", s=a["stay_s"])
    if act == "answer_ok":
        key = "a_ok_" + a["op"]
        return tr(lang, key, item=a["item"] or "-") if key in _T else tr(lang, "a_ok", op=a["op"])
    if act == "answer_ignored":
        key = "a_no_bed" if a["reason"] == "not_applicable" and a["item_id"] == "bed_needs_data" else "a_no_" + str(a["reason"])
        op = {"advanced": "Apply advanced"}.get(a["op"], a["op"][:1].upper() + a["op"][1:])
        return tr(lang, "a_no", op=op, why=tr(lang, key) if key in _T else str(a["reason"]))
    if act == "export_no":
        return tr(lang, "a_export_no", why=a["reason"])
    return tr(lang, "a_" + act)


def how_it_works(core: dict, lang: str) -> list:
    m = core["nightly_at_min"]
    kw = {"night": "%02d:%02d" % (m // 60, m % 60), "days": core["min_days"], "nights": core["stable_nights"],
          "review": core["review_nights"], "k": core["enter_k"], "v": "%g" % core["pass_speed_ms"]}
    return [(head, body.format(**kw)) for head, body in HOW[lang_of(lang)]]
