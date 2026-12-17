# tools/

Browser tests for the web MES, served by ERPNext at `/mes/<page>`.

- `samples.js`: sample ERPNext replies shared by the tests and preview.
- `check_web_pages.js`: tests the pages with mocked `/api/method/*` calls.
- `check_web_live.js`: signs in to ERPNext and tests every MES page in Chromium.

Run with Node and Playwright (`playwright`, or `playwright-core` with `CHROME_PATH`).

## PIS relay

- `pis_oee_reporter.py`: pulls `mes_oee.api.get_oee` from an MES site and pushes
  idempotent `OEE_REPORTED` events (OEE as percent, A/P/Q fractions included) to
  the PIS ingestion API. MES keeps owning the OEE formula; PIS stores the report
  as a reference metric next to schedule-vs-actual variance. Standard library
  only — see the module docstring for `MES_BASE_URL` / `PIS_BASE_URL` /
  `MES_API_KEY` / `MES_API_SECRET` and example invocations. The erpsim bench
  joins the shared `pis_mes_net` network, so inside it PIS is
  `http://pis-backend:8000`; from the host it is `http://localhost:8001`
  (start the `pis/` or `aps/` stack first so the network exists).
