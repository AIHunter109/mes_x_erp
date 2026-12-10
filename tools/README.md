# tools/

Browser tests for the web MES, served by ERPNext at `/mes/<page>`.

- `samples.js`: sample ERPNext replies shared by the tests and preview.
- `check_web_pages.js`: tests the pages with mocked `/api/method/*` calls.
- `check_web_live.js`: signs in to ERPNext and tests every MES page in Chromium.

Run with Node and Playwright (`playwright`, or `playwright-core` with `CHROME_PATH`).
