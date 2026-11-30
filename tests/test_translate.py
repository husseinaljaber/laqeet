"""Arabic for English job titles: right when it answers, silent when it doesn't understand."""
import pytest

from app.translate import title_ar


@pytest.mark.parametrize("en, ar", [
    ("Senior Protection Officer", "موظف حماية أول"),
    ("MEAL Officer - Deir Ezour", "موظف متابعة وتقييم - دير الزور"),
    ("Field Project Manager", "مدير مشروع ميداني"),
    ("Supply Chain Assistant", "مساعد سلسلة توريد"),
    ("Security & Liaison Officer", "موظف أمن وتواصل"),
    ("HR Officer (Damascus)", "موظف موارد بشرية - دمشق"),
    ("Admin Assistant", "مساعد إداري"),
    ("Assistant Project Manager", "مساعد مدير مشروع"),
    ("Deputy Country Director", "نائب مدير قطري"),
    ("Head of Finance", "رئيس قسم مالية"),
    ("Senior QA/QC Manager", "مدير ضبط جودة أول"),
    ("Protection Monitor - Female", "مراقب حماية - (أنثى)"),
    ("Graphic Designer", "مصمم جرافيك"),
    ("Accountant (Remote)", "محاسب - عن بعد"),
])
def test_known_titles(en, ar):
    assert title_ar(en) == ar


@pytest.mark.parametrize("title", [
    "محاسب",                                        # already Arabic
    "Mathematics Facilitator ميسر رياضيات",          # has its Arabic
    "Join our team as a Rockstar Ninja",             # words it doesn't know: says nothing
    "System Administrator & IT Support Engineer",    # two jobs in one title: no mix-up
    "",
])
def test_says_nothing_rather_than_guess(title):
    assert title_ar(title) is None
