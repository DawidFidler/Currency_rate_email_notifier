import html
import math
import os
import smtplib
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from typing import Callable
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

load_dotenv()

API_URL = "https://api.frankfurter.dev/v2/rates"
REQUEST_TIMEOUT = 10
MAX_OBSERVATION_AGE_DAYS = 14
WARSAW = ZoneInfo("Europe/Warsaw")


@dataclass(frozen=True)
class RatePoint:
    observation_date: date
    rate_pln: float


@dataclass(frozen=True)
class RateChange:
    percent: float
    change_pln: float


@dataclass(frozen=True)
class AssetReport:
    code: str
    name: str
    unit: str
    decimals: int
    latest: RatePoint
    weekly_change: RateChange
    monthly_change: RateChange
    yearly_change: RateChange


ASSETS = (
    ("EUR", "Euro", "1 EUR", 4),
    ("USD", "US Dollar", "1 USD", 4),
    ("CHF", "Swiss Franc", "1 CHF", 4),
    ("XAU", "Gold", "1 troy ounce", 2),
)


def _subtract_months(value: date, months: int) -> date:
    month_index = value.year * 12 + value.month - 1 - months
    year, month_index = divmod(month_index, 12)
    month = month_index + 1
    day = min(value.day, monthrange(year, month)[1])
    return date(year, month, day)


def _subtract_year(value: date) -> date:
    try:
        return value.replace(year=value.year - 1)
    except ValueError:
        return value.replace(year=value.year - 1, day=28)


def _fetch_rate_history(code: str, start_date: date, end_date: date) -> list[RatePoint]:
    response = requests.get(
        API_URL,
        params={
            "base": code,
            "quotes": "PLN",
            "from": start_date.isoformat(),
            "to": end_date.isoformat(),
        },
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()

    if not isinstance(payload, list):
        raise ValueError(f"Unexpected Frankfurter response for {code}: expected a list.")

    points = []
    for row in payload:
        if not isinstance(row, dict) or row.get("base") != code or row.get("quote") != "PLN":
            raise ValueError(f"Unexpected Frankfurter rate entry for {code}.")

        try:
            observation_date = date.fromisoformat(row["date"])
            rate = float(row["rate"])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"Invalid Frankfurter rate entry for {code}.") from error

        if not math.isfinite(rate) or rate <= 0:
            raise ValueError(f"Invalid non-positive rate returned for {code}.")
        if start_date <= observation_date <= end_date:
            points.append(RatePoint(observation_date, rate))

    if not points:
        raise ValueError(f"Frankfurter returned no PLN history for {code}.")

    return sorted(points, key=lambda point: point.observation_date)


def _calculate_change(
    history: list[RatePoint],
    period_start: Callable[[date], date],
) -> RateChange:
    latest = history[-1]
    target_date = period_start(latest.observation_date)
    earlier_points = [
        point for point in history if point.observation_date <= target_date
    ]

    if not earlier_points:
        raise ValueError(
            f"No historical rate available on or before {target_date.isoformat()}."
        )

    previous = earlier_points[-1]
    days_before_target = (target_date - previous.observation_date).days
    if days_before_target > MAX_OBSERVATION_AGE_DAYS:
        raise ValueError(
            f"Historical rate for {target_date.isoformat()} is too old "
            f"({previous.observation_date.isoformat()})."
        )

    percent_change = (latest.rate_pln / previous.rate_pln - 1) * 100
    return RateChange(
        percent=percent_change,
        change_pln=latest.rate_pln - previous.rate_pln,
    )


def get_reports(today: date) -> list[AssetReport]:
    history_start = today - timedelta(days=365 + MAX_OBSERVATION_AGE_DAYS)
    reports = []

    for code, name, unit, decimals in ASSETS:
        history = _fetch_rate_history(code, history_start, today)
        latest = history[-1]
        if (today - latest.observation_date).days > MAX_OBSERVATION_AGE_DAYS:
            raise ValueError(
                f"The latest {code} rate is stale: "
                f"{latest.observation_date.isoformat()}."
            )

        reports.append(
            AssetReport(
                code=code,
                name=name,
                unit=unit,
                decimals=decimals,
                latest=latest,
                weekly_change=_calculate_change(
                    history, lambda day: day - timedelta(days=7)
                ),
                monthly_change=_calculate_change(
                    history, lambda day: _subtract_months(day, 1)
                ),
                yearly_change=_calculate_change(history, _subtract_year),
            )
        )

    return reports


def _required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _format_rate(value: float, decimals: int) -> str:
    return f"{value:,.{decimals}f}"


def _change_indicator(percent: float) -> tuple[str, str, str]:
    if percent > 0:
        return "▲", "positive", "up"
    if percent < 0:
        return "▼", "negative", "down"
    return "•", "unchanged", "unchanged"


def _format_change_text(change: RateChange, include_amount: bool = False) -> str:
    arrow, _, direction = _change_indicator(change.percent)
    amount = f"{change.change_pln:+,.2f} PLN, " if include_amount else ""
    return f"{arrow} {amount}{change.percent:+.2f}% ({direction})"


def _format_change_html(change: RateChange, include_amount: bool = False) -> str:
    arrow, style, _ = _change_indicator(change.percent)
    colors = {
        "positive": "#188038",
        "negative": "#d93025",
        "unchanged": "#5f6368",
    }
    color = colors[style]
    amount = f"{change.change_pln:+,.2f} PLN, " if include_amount else ""
    return (
        f'<span style="color: {color}; font-weight: bold;">'
        f'{arrow} {amount}{change.percent:+.2f}%</span>'
    )


def _build_email(reports: list[AssetReport]) -> EmailMessage:
    text_rows = [
        "Gold and currency rates",
        "",
        "Asset | Current rate | Weekly | Monthly | Yearly",
        "-" * 76,
    ]

    table_rows = []
    for report in reports:
        current_rate = f"{_format_rate(report.latest.rate_pln, 2)} PLN"
        include_amount = report.code == "XAU"
        text_rows.append(
            f"{report.name} ({report.unit}) | {current_rate} | "
            f"{_format_change_text(report.weekly_change, include_amount)} | "
            f"{_format_change_text(report.monthly_change, include_amount)} | "
            f"{_format_change_text(report.yearly_change, include_amount)}"
        )

        table_rows.append(
            "<tr>"
            f"<td style=\"border: 1px solid #ddd; padding: 10px;\">"
            f"{html.escape(report.name)} ({html.escape(report.unit)})</td>"
            f"<td style=\"border: 1px solid #ddd; padding: 10px;\">"
            f"{current_rate}<br><small>{report.latest.observation_date:%Y-%m-%d}</small>"
            "</td>"
            f"<td style=\"border: 1px solid #ddd; padding: 10px;\">"
            f"{_format_change_html(report.weekly_change, include_amount)}</td>"
            f"<td style=\"border: 1px solid #ddd; padding: 10px;\">"
            f"{_format_change_html(report.monthly_change, include_amount)}</td>"
            f"<td style=\"border: 1px solid #ddd; padding: 10px;\">"
            f"{_format_change_html(report.yearly_change, include_amount)}</td>"
            "</tr>"
        )

    html_body = f"""\
<!doctype html>
<html lang="en">
<body style="font-family: Arial, sans-serif; color: #202124;">
  <h2>Gold and currency rates</h2>
  <table style="border-collapse: collapse; width: 100%;">
    <thead>
      <tr style="background: #f1f3f4;">
        <th style="border: 1px solid #ddd; padding: 10px; text-align: left;">Asset</th>
        <th style="border: 1px solid #ddd; padding: 10px; text-align: left;">Current rate</th>
        <th style="border: 1px solid #ddd; padding: 10px; text-align: left;">Weekly change</th>
        <th style="border: 1px solid #ddd; padding: 10px; text-align: left;">Monthly change</th>
        <th style="border: 1px solid #ddd; padding: 10px; text-align: left;">Yearly change</th>
      </tr>
    </thead>
    <tbody>
      {''.join(table_rows)}
    </tbody>
  </table>
</body>
</html>
"""

    message = EmailMessage()
    message["Subject"] = "Gold and Currency Rates"
    message.set_content("\n".join(text_rows))
    message.add_alternative(html_body, subtype="html")
    return message


def send_email() -> None:
    sender_email = _required_env("EMAIL_SENDER")
    receiver_email = _required_env("EMAIL_RECEIVER")
    gmail_key = _required_env("GMAIL_KEY")
    today = datetime.now(WARSAW).date()
    message = _build_email(get_reports(today))
    message["From"] = sender_email
    message["To"] = receiver_email

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=REQUEST_TIMEOUT) as smtp:
        smtp.login(sender_email, gmail_key)
        smtp.send_message(message)

    print("Email sent successfully.")


if __name__ == "__main__":
    send_email()
