# UNIGO X MOONSHOT 試用版部署

此版本採共同的示範資料與試用身分。請勿匯入正式會員資料或用於收款。

1. 在 Supabase 的 SQL Editor 開新查詢，執行 `supabase-demo.sql`。
2. 在 Supabase 的 Connect 視窗複製 Transaction pooler 的 PostgreSQL 連線字串，在自己的介面中填入資料庫密碼。
3. 在 Vercel 匯入 GitHub 儲存庫，根目錄留在儲存庫最外層，使用 Flask 預設組態。
4. 在 Vercel 的 Environment Variables 新增 `DATABASE_URL`，貼上完整連線字串。密碼及連線字串只填在 Vercel。
5. Deploy 後開啟網址，依序測試切換會員、教練、櫃檯，以及示範預約能否儲存。

本機試用仍可執行 `python3 server.py --port 3000`，使用原本的 SQLite。
