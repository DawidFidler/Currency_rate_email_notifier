# Gold & Currency Rates Email Notifier

A Python script that sends a daily email with current reference rates and weekly, monthly, and yearly percentage changes for gold, EUR, USD, and CHF. Rate history is fetched from the [Frankfurter API](https://frankfurter.dev/); no API key is required.

Gold is reported in PLN per troy ounce. Currency rates are reported in PLN per unit of currency. Percentage changes compare the latest available rate with the nearest available observation on or before the period's target date. The email uses green upward arrows for increases and red downward arrows for decreases.

## Requirements

- Python 3.11
- A Gmail account configured to send email
- GitHub Actions secrets (for scheduled runs):
  - `GMAIL_KEY`: Gmail app password
  - `EMAIL_SENDER`: sender email address
  - `EMAIL_RECEIVER`: recipient email address
