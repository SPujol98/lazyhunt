"""LinkedIn guest fragment: job criteria, location and posting age (task 7).

The guest ``jobPosting`` HTML already fetched carries LinkedIn's job criteria
list (seniority level, employment type, job function, industries), the
location and a relative posting age. They are appended to the stored offer
text as short labelled lines so the judge and the date extractor see them,
without any extra request. A fragment without them keeps today's text
byte-for-byte.
"""

import asyncio
from datetime import date
from pathlib import Path

from cva.fetch import FetchResponse
from cva.ingest import fetch_offer
from cva.ingest.dates import extract_dates
from cva.ingest.guest import parse_fragment

_FIXTURES = Path("tests/fixtures/guest")
_GUEST_URL = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4400000001"
_VIEW_URL = "https://www.linkedin.com/jobs/view/4400000001/"

_DESCRIPTION = (
    "About the roleLumen Orchard builds route planning software for small "
    "delivery fleets.You will design and maintain Python services and their APIs."
)
_CRITERIA_LINES = (
    "Seniority level: Mid-Senior level\n"
    "Employment type: Full-time\n"
    "Job function: Engineering and Information Technology\n"
    "Industries: Software Development\n"
    "Location: Valencia, Valencian Community, Spain\n"
    "Posted 2 weeks ago"
)


class _Fetcher:
    def __init__(self, body: str) -> None:
        self._body = body
        self.calls: list[str] = []

    async def get(self, url: str) -> FetchResponse:
        self.calls.append(url)
        return FetchResponse(200, self._body, url)


def _fixture(name: str) -> str:
    return (_FIXTURES / name).read_text(encoding="utf-8")


def test_fragment_appends_job_criteria_location_and_posted_age() -> None:
    data = parse_fragment(_fixture("linkedin_jobposting_criteria.html"))
    assert data is not None
    assert data.title == "Backend Developer (Python)"
    assert data.company == "Lumen Orchard"
    assert data.text == f"{_DESCRIPTION}\n\n{_CRITERIA_LINES}"


def test_fetch_offer_keeps_criteria_with_one_request_and_dates_read_them() -> None:
    fetcher = _Fetcher(_fixture("linkedin_jobposting_criteria.html"))
    offer = asyncio.run(fetch_offer(_VIEW_URL, fetcher=fetcher))
    assert fetcher.calls == [_GUEST_URL]  # no extra request for the criteria
    assert offer.source == "link"
    assert offer.text.endswith(_CRITERIA_LINES)
    assert "Seniority level: Mid-Senior level" in offer.text
    dates = extract_dates(offer.text, date(2026, 11, 28))
    assert dates.publicacion == "2026-11-14"


def test_fragment_without_criteria_keeps_todays_text_byte_for_byte() -> None:
    data = parse_fragment(_fixture("linkedin_jobposting_fragment.html"))
    assert data is not None
    assert data.text == (
        "About Northwind FinanceNorthwind Finance builds simple money tools for "
        "everyday budgeting, saving and payments. Our products help a growing "
        "community of customers keep track of their money every day.As we keep "
        "growing, 2 things are essential to our success: our people and our "
        "culture. Our teams were recognised with a regional workplace award "
        "this year."
    )


def test_criteria_item_without_value_is_skipped() -> None:
    body = (
        '<div class="show-more-less-html__markup">Body text.</div>'
        '<ul class="description__job-criteria-list">'
        '<li class="description__job-criteria-item">'
        '<h3 class="description__job-criteria-subheader">Seniority level</h3>'
        '<span class="description__job-criteria-text"> </span></li>'
        '<li class="description__job-criteria-item">'
        '<h3 class="description__job-criteria-subheader">Employment type</h3>'
        '<span class="description__job-criteria-text">Internship</span></li>'
        "</ul>"
    )
    data = parse_fragment(body)
    assert data is not None
    assert data.text == "Body text.\n\nEmployment type: Internship"
