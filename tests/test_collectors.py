"""Tests for multi-source job collectors."""

from __future__ import annotations

from unittest.mock import MagicMock

from src.collectors.ashby import AshbyCollector
from src.collectors.greenhouse import GreenhouseCollector
from src.collectors.lever import LeverCollector
from src.collectors.linkedin_alerts import parse_linkedin_alert_html
from src.collectors.public_feeds import ArbeitnowCollector, RemotiveCollector


def _mock_session_with_json(payload: object, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    session = MagicMock()
    session.get.return_value = resp
    return session


def test_parse_linkedin_alert_html() -> None:
    sample_html = """
    <html><body>
      <table>
        <tr>
          <td>
            <a href="https://www.linkedin.com/comm/jobs/view/4011223344/?trackingId=xyz">
              Backend Developer Intern (Python)
            </a>
            <div>Razorpay · Bengaluru, Karnataka, India</div>
            <div>Easy Apply</div>
          </td>
        </tr>
        <tr>
          <td>
            <a href="https://www.linkedin.com/jobs/view/software-intern-4099887766?refId=abc">
              Software Engineer Intern
            </a>
            <div>Postman</div>
            <div>Remote, India</div>
          </td>
        </tr>
      </table>
    </body></html>
    """
    jobs = parse_linkedin_alert_html(sample_html, plain_body="Python Flask Docker AWS")
    assert len(jobs) == 2
    assert jobs[0].source == "linkedin"
    assert jobs[0].external_id == "4011223344"
    assert jobs[0].apply_url == "https://www.linkedin.com/jobs/view/4011223344/"
    assert jobs[0].company == "Razorpay"
    assert "Bengaluru" in jobs[0].location
    assert jobs[0].is_easy_apply is True

    assert jobs[1].external_id == "4099887766"
    assert jobs[1].apply_url == "https://www.linkedin.com/jobs/view/4099887766/"
    assert jobs[1].company == "Postman"


def test_parse_linkedin_multiline_anchor_card() -> None:
    multiline_html = """
    <html><body>
      <table><tr><td>
        <a href="https://www.linkedin.com/comm/jobs/view/4123456789/">
          <div>Backend Developer Intern</div>
          <div>Pronnel · Noida (On-site)</div>
          <div>Easy Apply</div>
        </a>
      </td></tr>
      <tr><td>
        <a href="https://www.linkedin.com/comm/jobs/view/4987654321/">
          <div>Product Manager</div>
          <div>OtherCo · Bengaluru</div>
        </a>
      </td></tr></table>
    </body></html>
    """
    jobs = parse_linkedin_alert_html(multiline_html, plain_body="Product Manager OtherCo")
    assert len(jobs) == 2
    assert jobs[0].title == "Backend Developer Intern"
    assert jobs[0].company == "Pronnel"
    assert jobs[0].location == "Noida (On-site)"
    assert jobs[0].is_easy_apply is True
    # Multi-job digest must not pollute individual job cards with excluded terms from other jobs
    assert "Manager" not in jobs[0].jd_text


def test_greenhouse_lever_ashby_and_public_collectors() -> None:
    gh_session = _mock_session_with_json(
        {
            "jobs": [
                {
                    "id": 101,
                    "title": "Python Intern",
                    "absolute_url": "https://boards.greenhouse.io/postman/jobs/101",
                    "location": {"name": "Bengaluru"},
                    "content": "<p>Build <strong>Flask</strong> APIs.</p>",
                }
            ]
        }
    )
    gh_jobs = GreenhouseCollector(["postman"], session=gh_session).collect()
    assert len(gh_jobs) == 1
    assert gh_jobs[0].external_id == "postman:101"
    assert gh_jobs[0].jd_text == "Build Flask APIs."

    lever_session = _mock_session_with_json(
        [
            {
                "id": "abc-99",
                "text": "SDE Intern",
                "hostedUrl": "https://jobs.lever.co/cred/abc-99",
                "categories": {"location": "Bengaluru"},
                "descriptionPlain": "Python and Docker experience.",
            }
        ]
    )
    lever_jobs = LeverCollector(["cred"], session=lever_session).collect()
    assert len(lever_jobs) == 1
    assert lever_jobs[0].company == "CRED"

    ashby_session = _mock_session_with_json(
        {
            "jobs": [
                {
                    "id": "ash-1",
                    "title": "Cloud Intern",
                    "jobUrl": "https://jobs.ashbyhq.com/linear/ash-1",
                    "isRemote": True,
                    "descriptionPlain": "AWS and Linux.",
                }
            ]
        }
    )
    ashby_jobs = AshbyCollector(["linear"], session=ashby_session).collect()
    assert len(ashby_jobs) == 1
    assert ashby_jobs[0].location == "Remote"

    rem_session = _mock_session_with_json(
        {
            "jobs": [
                {
                    "id": 77,
                    "title": "Backend Intern",
                    "company_name": "RemoteCo",
                    "candidate_required_location": "Worldwide",
                    "url": "https://remotive.com/remote-jobs/77",
                    "salary": "INR 20,000/month",
                    "description": "<p>Python</p>",
                }
            ]
        }
    )
    rem_jobs = RemotiveCollector(session=rem_session).collect()
    assert len(rem_jobs) == 1
    assert "INR 20,000/month" in rem_jobs[0].jd_text

    arb_session = _mock_session_with_json(
        {
            "data": [
                {
                    "slug": "python-dev-1",
                    "title": "Python Developer Intern",
                    "company_name": "ArbeitCo",
                    "location": "Remote",
                    "remote": True,
                    "url": "https://www.arbeitnow.com/view/python-dev-1",
                    "description": "<p>Docker &amp; pytest</p>",
                }
            ]
        }
    )
    arb_jobs = ArbeitnowCollector(session=arb_session).collect()
    assert len(arb_jobs) == 1
    assert arb_jobs[0].jd_text == "Docker & pytest"
