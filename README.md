# FlipFinder

Finds underpriced second-hand items on eBay UK and sends you a Telegram alert
with the price, expected resale, estimated profit and a link. **You** decide
and buy: nothing is bought automatically.

It covers **84 targets** across film cameras, lenses, digital compacts,
music gear, consoles and retro, Apple and tech, coats and jackets, and
kitchen and home. All of them live in `config/targets.yaml`, so they're easy
to change.

---

## How it works

1. Every 10 minutes, GitHub runs a scan for free. Each scan searches about 20
   targets for **newly listed** items, rotating through the list:
   - priority 1 targets are checked about every 23 minutes
   - priority 2 about every 46 minutes
   - priority 3 about every 90 minutes
2. Every listing is checked against the target's model filters and global
   junk filters ("case only", "for parts", "replica" and so on), then scored:

   ```
   net resale = expected resale − selling fees − your resale postage
   risk       = untested (−35%), no returns (−5%), new seller (−10%)
   profit     = net resale × (1 − risk) − (price + postage)
   ```

   It alerts if profit ≥ **£20**, ROI ≥ **30%** and cost ≤ **£300**. All of
   these are set in `config/settings.yaml`.
3. For promising items, it reads the full listing (returns policy and
   description) and rescores it. Hidden faults like "shutter sticks" kill
   the alert.
4. Optional: Claude reads the listing and main photo and adds a one-line
   verdict and red flags to the alert.
5. **Auctions** are only alerted when they end within 3 hours. The alert
   gives you a **max bid**: the most you can pay and still hit your profit
   target.
6. Each night, a job refreshes the **price guide** from live UK Buy It Now
   listings. It uses whichever is lower, your estimate or the market figure,
   so it errs on the cautious side.

It uses about **4,500 eBay API calls a day**, within the free 5,000.

---

## Setup (about 30 minutes)

### 1. eBay keys

1. At **developer.ebay.com**, go to *Application Keys* → create a **Production** keyset.
2. eBay will ask you to handle *Marketplace Account Deletion* notifications
   before production keys work. FlipFinder doesn't store any eBay user
   data, so choose the **exemption** option ("I do not persist eBay data")
   on the *Alerts & Notifications* page.
3. Copy the **App ID (Client ID)** and **Cert ID (Client Secret)**.

### 2. Telegram bot

1. In Telegram, message **@BotFather** → `/newbot` → pick a name → copy the **bot token**.
2. Send any message to your new bot.
3. Open `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` in a browser
   and copy the number in `"chat":{"id": …}`. That's your **chat ID**.

### 3. GitHub

1. Create a free account at github.com, then a **new repository**, for
   example `flipfinder`.
   - **Public repo (recommended):** GitHub Actions minutes are unlimited.
     Your search list is visible, but your keys stay secret.
   - **Private repo:** only 2,000 free minutes a month. Change the cron in
     `.github/workflows/scan.yml` to `*/30 * * * *` (every 30 minutes) to
     stay within it.
2. Upload all the files in this folder. You can drag the unzipped folder
   into the repo page with *Add file → Upload files*, but check that the
   `.github` folder uploads too. If it doesn't, create the three workflow
   files by hand from `.github/workflows/`.
3. Go to **Settings → Secrets and variables → Actions → New repository secret** and add:

   | Name | Value |
   |---|---|
   | `EBAY_CLIENT_ID` | eBay App ID |
   | `EBAY_CLIENT_SECRET` | eBay Cert ID |
   | `TELEGRAM_BOT_TOKEN` | from BotFather |
   | `TELEGRAM_CHAT_ID` | from getUpdates |
   | `ANTHROPIC_API_KEY` | *optional*, enables AI vetting (costs pennies a day) |

4. Go to **Actions** → enable workflows if asked.
5. Run **refresh-prices** once (*Run workflow*), then **scan** once.
   You should see alerts, or a log line like
   `run 1: searched 20 targets, 31 API calls, 0 alerts`.

After that it runs by itself.

### Test locally (optional)

```bash
pip install -r requirements.txt
python -m unittest discover -s tests          # tests with fake eBay data
python -m flipfinder.scan --fixtures tests/fixtures --dry-run
python -m flipfinder.check                    # config summary + which keys are set
python -m flipfinder.check --telegram         # sends a test Telegram message
```

---

## Controlling it from Telegram

Message the bot. It reads commands at the start of each scan, so replies can take 10 minutes or so.

- `/stock 334` sets what is tied up in unsold stock. `/stock +22` after a buy, `/stock -16` after a sale (use what it cost you).
- Over `stock.limit` in `settings.yaml`, only standout deals alert.
- `/pause`, `/resume`, `/status`.

Camera prices come from `config/sold_prices.yaml` (UK sold listings). Refresh that file and its `checked` date
every few months. After 120 days it is ignored and the older figures are used.

## Tuning it

- **Too many alerts:** raise `min_profit` (e.g. 30) or `min_roi` (e.g. 0.4).
- **Too few alerts:** lower `min_profit` to 15, or check the `resale` figures
  in `targets.yaml` against eBay **sold** listings (search on eBay, then
  filter *Sold items*).
- **A target keeps alerting the wrong thing:** tighten its `must:` or
  `exclude:` regex.
- **Add a target:** copy a line in `targets.yaml` and give it a unique `id`.
  Start `resale` low; it's better to miss a deal than to overpay.
- **Business seller:** if you register as a business on eBay, set
  `sell_fee_rate: 0.128` and `sell_fee_fixed: 0.30`.

## Your side of the hustle

See **RESELLING.md** for the buy → test → photograph → list routine,
category testing checklists, and how to avoid fakes.

## Rules worth knowing

- Uses eBay's official Browse API within its free limits. It doesn't scrape
  Vinted or Facebook, which ban bots. Use their own saved-search alerts.
- It never buys for you. Always open the listing and check photos before buying.
- Buying to resell is **trading**. HMRC's £1,000 trading allowance covers
  small amounts, and platforms report sellers with 30+ sales or about
  £1,700+ a year. Keep a simple spreadsheet of buys, sales, fees and
  postage.
