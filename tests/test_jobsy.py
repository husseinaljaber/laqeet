"""job.sy pages: one vacancy per page, read from its table; applying needs a job.sy account."""
from app import direct_apply as da
from app.sources import web_portals as wp

PAGE = """<div id='tableRow'><div id='tableCell' class='bold captionClass2'>Job Title </div><div id='tableCell'   >Re-advertised : Finance Assistant</div></div>
<div id='tableRow'><div id='tableCell' class='bold captionClass2'>To work for </div><div id='tableCell'   >DRC | Danish Refugee Council</div></div>
<div id='tableRow'><div id='tableCell' class='bold captionClass2'>Country </div><div id='tableCell'   >Syria</div></div>
<div id='tableRow'><div id='tableCell' class='bold captionClass2'>City </div><div id='tableCell'   >Hamah / Aleppo</div></div>
<div id='tableRow'><div id='tableCell' class='bold captionClass2'>Field of Work </div><div id='tableCell'   >Humanitarian/Disasters</div></div>
<div id='tableRow'><div id='tableCell' class='bold captionClass2'>Job Type </div><div id='tableCell'   >Full time</div></div>
<div id='tableRow'><div id='tableCell' class='bold captionClass2'>Posted On </div><div id='tableCell'   >Dec 09, 2026</div></div>
<div id='tableRow'><div id='tableCell' class='bold captionClass2'>Expiry Date </div><div id='tableCell'   >Dec 28, 2099</div></div>
<a href='../../file/download.php?path=8580390464.pdf'>Requirements</a>"""


class _R:
    def __init__(self, text, code=200):
        self.text, self.status_code = text, code


class _C:
    def get(self, url, timeout=None):
        jid = int(url.rsplit("=", 1)[1])
        return _R(PAGE) if 100 <= jid <= 105 else _R("<html></html>")


def test_reads_newest_vacancies():
    jobs = wp.scrape_jobsy(_C(), window=10, floor=100)
    assert len(jobs) == 6
    j = jobs[0]
    assert j.title == "Finance Assistant"
    assert j.employer == "DRC | Danish Refugee Council"
    assert j.cities == ["حماة", "حلب"]
    assert j.deadline == "2099-12-28"
    assert j.sector == "ngo"
    assert j.details_url.endswith("8580390464.pdf")
    assert j.apply_url == "https://www.job.sy/company/vacancy/view.php?id=105"


def test_job_page_is_an_account_apply_path():
    u = "https://www.job.sy/company/vacancy/view.php?id=52836"
    assert da.requires_portal_account(u)
