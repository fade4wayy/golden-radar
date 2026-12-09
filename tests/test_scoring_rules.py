"""The scoring core against the examples of the case statement, two real episodes and sanity checks."""

import pytest

from golden_radar.scoring import score_news

# headline, lead category, its level, impact
CASE_EXAMPLES = [
    ("Цена золота обновила максимум", "eco", 3, 3),
    ("Нацбанк поднял ставку", "eco", 1, -1),
    ("Курс доллара вырос", "eco", 2, 1),
    ("Введена пошлина на ввоз оборудования из ЕАЭС", "eco", 2, -2),
    ("Подорожало дизельное топливо", "eco", 2, -2),
    ("Приняты поправки в закон о недрах", "pol", 3, -1),
    ("Обновлены требования к лицензиям на недропользование", "pol", 3, -1),
    ("Изменился порядок ввоза оборудования из-за рубежа", "pol", 2, -1),
    ("Назначен новый руководитель профильного ведомства", "pol", 2, 0),
    ("Жители села обратились к компании с предложением по ремонту дороги", "soc", 2, 1),
    ("В регионе открыт новый колледж горного дела", "soc", 2, 2),
    ("Профсоюз обсуждает условия труда в отрасли", "soc", 2, 0),
    ("Отток специалистов за рубеж", "soc", 1, -1),
    ("Веерные отключения электроэнергии зимой", "tech", 3, -2),
    ("Перевал закрыт из-за снега", "tech", 2, -2),
    ("Хакеры атаковали промышленные компании региона", "tech", 2, -2),
    ("Новая технология извлечения золота снижает расход реагентов", "tech", 2, 2),
    ("В Таласской области землетрясение 5 баллов", "nat", 3, -3),
    ("Штормовое предупреждение", "nat", 1, -1),
    ("Маловодье на реках снизит выработку ГЭС", "nat", 2, -2),
    ("Вспышка заболевания в регионе", "nat", 1, -1),
]

NOT_ABOUT_THE_COMPANY = [
    "Результаты футбольного матча: «Дордой» обыграл «Абдыш-Ату»",
    "Открытие ресторана в Бишкеке",
    "Новости шоу-бизнеса: певица выпустила альбом",
    "Кыргызстанский боксер завоевал золото чемпионата Азии",
    "В Японии произошло землетрясение магнитудой 7",
    "Нацбанк отозвал лицензию у страховой компании",
    "В Кыргызстане на шесть месяцев запретили ввоз гипсокартона",
    "Курс валют в коммерческих банках 21 октября: рубль заметно подорожал",
]


@pytest.mark.parametrize("title, category, level, impact", CASE_EXAMPLES)
def test_case_examples(title, category, level, impact):
    score = score_news(title)
    assert score.categories[category] == level
    assert max(score.categories.values()) == level, "the example's own category leads"
    assert score.impact == impact
    assert score.tone == {1: "положительная", 0: "нейтральная", -1: "отрицательная"}[(impact > 0) - (impact < 0)]
    assert score.departments and score.explanation and score.lead_driver


@pytest.mark.parametrize("title", NOT_ABOUT_THE_COMPANY)
def test_not_about_the_company_is_zero_everywhere(title):
    score = score_news(title)
    assert score.impact == 0 and not any(score.categories.values()) and not score.departments


def test_october_2020_conflict_with_residents_is_critical():
    score = score_news("Жители Таласа вышли на митинг против разработки месторождения Джеруй, подожгли здание "
                       "фабрики, работы остановлены")
    assert score.impact == -5 and score.categories["soc"] == 5


def test_january_2026_fatal_rock_fall_is_critical():
    score = score_news("На руднике Джеруй произошел отрыв горной массы, погиб рабочий подрядной организации, "
                       "создана госкомиссия")
    assert score.impact == -5 and score.categories["tech"] == 5
    assert 10 in score.departments  # labour safety is the first to know


def test_departments_follow_the_factor():
    assert 7 in score_news("Перевал закрыт из-за снега").departments   # procurement and logistics
    assert 8 in score_news("Курс доллара вырос").departments           # finance
    assert 3 in score_news("Веерные отключения электроэнергии зимой").departments  # energy


def test_the_same_event_is_stronger_near_the_site():
    near = score_news("В Таласской области землетрясение 5 баллов")
    far = score_news("В Нарынской области землетрясение 5 баллов")
    assert abs(near.impact) > abs(far.impact) and near.categories["nat"] > far.categories["nat"] > 0


def test_direction_words_flip_the_sign():
    closed = score_news("Перевал Отмок закрыт из-за снегопада")
    opened = score_news("Перевал Отмок вновь открыт для движения")
    assert closed.impact < 0 < opened.impact


def test_a_denied_bad_thing_is_zero_and_a_lifted_one_is_good():
    assert score_news("Перевал Отмок не закрыт, движение идет в обычном режиме").impact == 0
    assert score_news("На перевале Тоо-Ашуу сняли ограничения для грузовиков").impact > 0
    assert score_news("Минприроды: угрозы прорыва хвостохранилища Джеруй нет").impact >= 0


def test_a_mixed_headline_sums_its_two_parts():
    mixed = score_news("Цена золота выросла, но сом укрепился до годового максимума")
    assert 0 < mixed.impact < score_news("Цена золота выросла").impact + 1
    assert score_news("Правительство продлило лицензию «Альянс Алтын», но повысило ставку роялти").impact > -3


def test_kyrgyz_headline_about_the_site_is_seen():
    assert score_news("Жээрүй кенинде иштеген кенчилер иш таштоо жарыялашты").impact < 0
    assert score_news("Тоо-Ашуу ашуусу кар көчкү коркунучунан улам убактылуу жабылды").impact <= -2


def test_price_direction():
    assert score_news("Цена на золото упала на 3%").impact < 0 < score_news("Цена золота выросла").impact


def test_company_mention_takes_its_category_from_the_news():
    score = score_news("«Альянс Алтын» перечислил в бюджет 11 млрд сомов налогов")
    assert score.impact > 0 and score.categories["eco"] >= 3


def test_a_direct_event_goes_to_its_own_channel():
    revoked = score_news("Кабмин отозвал лицензию у «Альянс Алтын»")
    assert revoked.impact <= -4 and revoked.lead_driver == "subsoil_law" and revoked.categories["pol"] >= 4
    assert score_news("«Альянс Алтыну» продлили лицензию на Джеруй до 2045 года").impact >= 4
    assert score_news("Нацбанк отозвал лицензию у страховой компании").impact == 0  # without the company it is not its licence


def test_a_unit_named_in_the_headline_carries_the_score():
    line = score_news("На ЗИФ Джеруй запустили новую линию измельчения")
    assert line.impact > 0 and line.categories["tech"] >= 3 and line.departments[0] == 2
    assert score_news("Малая ГЭС «Джеруй» выдала первый ток").departments[0] == 3


def test_a_reduced_fine_is_a_relief_not_a_fine():
    assert score_news("Суд отменил штраф руднику в Таласе").impact > 0
    assert score_news("Экотехинспекция оштрафовала рудник в Таласе на 5 млн сомов").impact <= -3
    assert score_news("Золото отыграло падение и обновило исторический максимум").impact > 0


def test_explanation_names_the_factor_and_the_level():
    score = score_news("Перевал Отмок закрыт из-за снегопада")
    assert "Дороги и перевалы" in score.explanation and "Уровень" in score.explanation
    lead = score.trace["fired"][0]
    assert lead["level"] == lead["base"] + lead["closeness"] + lead["strength"] + lead["shift"]


def test_the_short_explanation_is_one_sentence_about_the_company():
    score = score_news("Перевал Отмок закрыт из-за снегопада")
    assert "Закупки и логистика" in score.summary and "Уровень" not in score.summary and len(score.summary) < 200
    assert "не начисляется" in score_news("Слухи о закрытии перевала Отмок опровергли").summary
    assert score_news("Сборная выиграла матч").summary


def test_more_sources_raise_confidence_not_strength():
    one = score_news("Перевал Отмок закрыт из-за снегопада", n_sources=1)
    three = score_news("Перевал Отмок закрыт из-за снегопада", n_sources=3)
    assert three.confidence > one.confidence and three.impact == one.impact


def test_a_promise_to_lift_is_not_a_lift():
    assert score_news("Глава Минэнерго рассказал, когда снимут лимиты на электричество").impact < 0
    assert score_news("Президент объяснил, когда в КР могут снять ограничения на потребление электроэнергии").impact < 0
    assert score_news("В Таласской области сняли ограничения на потребление электроэнергии").impact > 0


def test_a_planned_event_is_weaker_than_a_sudden_one():
    planned = score_news("Экотехинспекция проведёт плановую проверку горных предприятий Таласской области")
    sudden = score_news("Экотехинспекция начала внеплановую проверку горных предприятий Таласской области")
    assert abs(planned.impact) < abs(sudden.impact)


def test_a_postponed_bad_thing_is_not_bad():
    assert score_news("Повышение тарифа на электроэнергию для промышленности перенесли на неопределённый срок").impact >= 0
    assert score_news("Перевал Отмок закрыт на неопределённый срок: дорогу завалило").impact < 0


def test_a_namesake_and_a_profession_are_not_incidents():
    assert score_news("В Бишкеке открылся ювелирный салон «Джеруй» с украшениями из серебра").impact == 0
    assert score_news("«Альянс Алтын» открыл в Таласе учебный центр для подготовки машинистов и взрывников").impact > 0


def test_one_factor_with_a_good_and_a_bad_part_is_not_good_news():
    assert score_news("Электроснабжение Таласской области восстановлено, хотя энергетики не исключают повторных отключений").impact <= 0


# ---- reading the material: kind, facts, confirmation, effect per department ----

ARTICLE = "Перевал закрыт для всех видов транспорта. Движение откроют после расчистки дороги. " * 3


def test_a_tip_is_not_an_event():
    score = score_news("Тепловой насос при лимитах: как обогревать дом без перегрузок")
    assert score.kind == "guide" and score.impact == 0 and not score.departments


def test_a_plan_is_weaker_than_the_fact():
    plan = score_news("Кабмин предлагает повысить ставку роялти на золото")
    fact = score_news("Кабмин повысил ставку роялти на золото")
    assert plan.kind == "plan" and fact.kind == "decision"
    assert fact.impact_exact < plan.impact_exact < 0


def test_an_attempt_to_avert_a_risk_is_not_the_risk():
    score = score_news("Кыргызстан ведет переговоры с Западом, чтобы защитить банки от новых санкций")
    assert score.impact == 0 and score.lead_driver == "sanctions_trade"


def test_the_most_affected_department_carries_the_score():
    score = score_news("Перевал Отмок закрыт из-за лавины")
    top = score.effects[0]
    assert top["id"] == 7 and top["score"] == score.impact < 0   # procurement and logistics
    assert top["text"] and top["check"]
    assert all(abs(e["score"]) <= abs(top["score"]) for e in score.effects)


def test_a_department_living_on_a_stock_is_hit_only_by_a_long_closure():
    plant = lambda score: next(e for e in score.effects if e["id"] == 2)   # the gold recovery plant
    short = plant(score_news("Перевал Отмок закрыт из-за лавины на трое суток"))
    long = plant(score_news("Перевал Отмок закрыт из-за лавины на три недели"))
    assert short["score"] == 0 and "запас" in short["note"]
    assert long["score"] < 0 and long["text"]


def test_how_long_it_lasts_changes_the_strength():
    hours = score_news("Перевал Отмок закрыт на три часа из-за лавины")
    plain = score_news("Перевал Отмок закрыт из-за лавины")
    year = score_news("Перевал Отмок закрыт до конца года из-за лавины")
    assert year.impact_exact <= plain.impact_exact < hours.impact_exact < 0
    assert year.half_life > plain.half_life


def test_confirmation_needs_an_official_body_or_a_second_outlet():
    title = "Перевал Отмок закрыт из-за лавины"
    alone = score_news(title, body=ARTICLE)
    official = score_news(title, body="Об этом сообщили в МЧС. " + ARTICLE)
    twice = score_news(title, body=ARTICLE, n_sources=2)
    headline_only = score_news(title)
    assert alone.confirmed is False and official.confirmed and twice.confirmed and headline_only.confirmed is None
    assert alone.confidence == pytest.approx(headline_only.confidence / 2)
    assert official.confidence > headline_only.confidence


@pytest.mark.parametrize("title", [
    "Забастовка на Джеруе завершилась",
    "Рабочие Джеруя прекратили забастовку и вышли на смену",
    "Пожар на фабрике Джеруй потушен, производство возобновлено",
    "Кабмин отменил роялти для золотодобывающих компаний",
    "Тариф на электроэнергию для промышленности снизят на 10%",
    "Лицензию «Альянс Алтын» восстановили",
])
def test_the_end_of_a_bad_thing_is_good_news(title):
    assert score_news(title).impact > 0


@pytest.mark.parametrize("title", [
    "Счета «Альянс Алтын» арестованы",
    "«Альянс Алтын» сократит 300 сотрудников",
    "Вахтовый автобус с работниками Джеруя попал в ДТП на перевале Отмок, пострадали шесть человек",
    "Жерүй кенинде жумушчулар иш таштады",
    "Лицензию ТЗРК приостановили",
])
def test_a_loss_of_the_company_needs_no_special_word(title):
    assert score_news(title).impact <= -3


@pytest.mark.parametrize("title", [
    "На золотом руднике в Мали при обрушении погибли 40 человек",
    "Учителя Оша объявили забастовку",
    "В Бишкеке золотые украшения подорожали перед праздниками",
    "Кыргызстан на полгода закрывает границы для импортного картофеля",
    "Минздрав обвинили в срыве поставок лекарств для онкобольных",
])
def test_other_trades_and_other_countries_are_not_ours(title):
    assert score_news(title).impact == 0


def test_no_victims_does_not_make_an_event_stronger():
    title = "В Таласской области произошло землетрясение"
    calm = score_news(title, "Пострадавших нет, разрушений не зафиксировано.")
    assert abs(calm.impact) <= abs(score_news(title).impact)
    assert abs(score_news("Жители Таласского района пожаловались на гибель рыбы в реке Талас").impact) < 5


def test_a_clean_inspection_is_a_relief_not_a_triumph():
    score = score_news("Проверка Госэкотехинспекции не выявила нарушений на хвостохранилище Джеруя")
    assert 0 < score.impact <= 2


def test_the_essence_may_be_in_the_text_when_the_company_is_named_there():
    score = score_news("Заседание кабмина: какие решения приняты",
                       "Кабинет министров рассмотрел двенадцать вопросов. Кабмин принял решение приостановить лицензию "
                       "ОсОО «Альянс Алтын» на месторождение Джеруй. Также утверждён план посевных работ.")
    assert -3 <= score.impact < 0 and "Джеруй" in score.trace["from_text"]
    assert score_news("Заседание кабмина: какие решения приняты", "Утверждён план посевных работ.").impact == 0
