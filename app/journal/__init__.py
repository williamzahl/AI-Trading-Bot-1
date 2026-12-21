"""Trade-journal: egen Telegram-bot som ber deg journale hver trade med en gang den lukkes.

MT5 (Trade_Journal.mq5) -> POST /journal/mt5 -> varsel med knapper -> steg-for-steg-journal -> PDF.
Manuelle trades (ATAS / MNQ / MES): /trade i Telegram.
Helt adskilt fra trading-boten: egen token (JOURNAL_TELEGRAM_BOT_TOKEN) og egne tabeller (jr_*).
"""
