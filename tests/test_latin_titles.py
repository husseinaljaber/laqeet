"""A French or English ad is one job with a real title, shown in Arabic with the original between brackets."""
from app import extract as ex
from app.translate import title_ar

FR_AD = """Opportunité d’emploi exceptionnelle dans le domaine du tourisme médical pour les francophones
Une clinique spécialisée dans le tourisme médical recherche des conseillers médicaux maîtrisant parfaitement le français afin de rejoindre son équipe.
Profil recherché :
- Excellente maîtrise de la langue française.
- Au moins 6 mois d’expérience dans le domaine du tourisme médical.
Nous offrons :
- 📍 Un emplacement à seulement 5 minutes d’une station de Métrobus.
- 💰 Un bon salaire mensuel, à déterminer lors de l’entretien.
- 💶 Des commissions élevées sur les ventes, payées en euros.
- 🤝 L’opportunité de rejoindre une équipe professionnelle et dynamique.
📩 Pour postuler, veuillez remplir le formulaire ci-dessous :
https://forms.gle/sa7s1Aq6hSRreh5D6
https://jobsintr.net/jobs/oaya"""


def test_french_ad_is_one_job():
    jobs = ex.extract(FR_AD, source="jobsintr", post_url="https://t.me/jobsintr/94024", posted_at=None, country="tr")
    assert [j.title for j in jobs] == ["conseillers médicaux"]


def test_sentences_are_not_titles():
    for t in ("Un bon salaire mensuel, à déterminer lors de l entretien", "Des commissions élevées sur les ventes, payées en euros",
              "Define KPIs for each platform and campaign", "Job Code: HR-26-20-BA178-BARD", "University degree in Law",
              "Levant24 is an independent Syrian media organization", "Good communication"):
        assert ex.is_broken_title(t), t
    for t in ("Project Manager", "Sales Executive (French, English & Italian Markets)", "Video Editor", "conseillers médicaux",
              "Arapça bilen satış danışmanı", "محاسب أول (Senior Accountant)"):
        assert not ex.is_broken_title(t), t


def test_title_in_arabic():
    assert title_ar("conseillers médicaux") == "مستشارين طبيين"
    assert title_ar("Field ALS Specialist") == "أخصائي ALS ميداني"
    assert title_ar("Project Manager") == "مدير مشروع"
    assert title_ar("محاسب") is None
