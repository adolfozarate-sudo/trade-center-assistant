# Trade Center Assistant — ThinkCentre Home Lab

Self-hosted futures trading journal, level confluence tracker, and WSGTA discipline engine built for **Ubuntu + Docker + Tailscale**.

## Features Included
- **Multi-Broker CSV Importer**: Auto-detects **Tradovate `Performance.csv`**, **Tradovate `Orders.csv`** (reconstructs OCO brackets, trailed stops, and hidden stop-order slippage), and **TopstepX** CSVs.
- **Guardrail & Discipline Engine** (configurable in UI):
  - **Max Daily Loss**: `-$600`
  - **Daily Profit Goal**: `+$1,200` (WSGTA Rule #7)
  - **Consecutive Loss Pause**: `3` losses (WSGTA Rule #5 & #13)
  - **Micros-First Scaling Gate**: Flags Mini trades (`ES`, `NQ`, `NG`, `GC`) taken before daily net P&L reaches `+$200`
  - **WSGTA Rules #1, #2, #4**: Automated checks for stop orders, averaging/concurrent open legs, and trailing stops into profit
- **Key Levels & Chart Screenshots**:
  - Track **PDH/PDL**, **Weekly H/L**, **LVLS (Vincent Desiano)**, **Rocket Scooter (MM Hedging/Liquidity)**, and **WSGTA Pivot/EMA (9/15/30/65/200)**
  - Paste chart screenshots directly with **Cmd+V / Ctrl+V** (persisted in `./data/screenshots`)

## Deploy on Your Lenovo ThinkCentre (Ubuntu + Tailscale)

1. Copy the `trade-center-assistant` folder to your ThinkCentre (e.g. `~/trade-center-assistant`).
2. Start the container:
   ```bash
   cd ~/trade-center-assistant
   docker compose up -d --build
   ```
3. Open from your Mac, iPad, or phone over Tailscale:
   - `http://<your-thinkcentre-tailscale-ip>:3080`
   - or `http://<thinkcentre-hostname>:3080` (with MagicDNS)

All trades, levels, notes, and pasted screenshots are stored persistently in `./data/journal.db` and `./data/screenshots/`.
