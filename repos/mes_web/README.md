# mes_web

The MES pages served by ERPNext itself, at `/mes/<page>`, without AppSmith. The page files are maintained directly in `mes_web/pages/`; `mes_web/web/mes-bridge.js` provides the
`appsmith` compatibility API the pages use. Calls run as the signed-in ERPNext user (session cookie + CSRF token); no API key
reaches the browser. See `docs/MES-WEB.md`.
