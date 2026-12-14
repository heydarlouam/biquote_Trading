"""Opt-in live Biquote metadata verification for the seven target instruments."""
from __future__ import annotations

import json
import os
import unittest

from biquote_trading.catalogue import BiquoteDemoInstrumentProvider


TARGET_SYMBOLS = (
    "BTCUSD",
    "ETHUSD",
    "UKOIL",
    "US30",
    "USOIL",
    "XAGUSD",
    "XAUUSD",
)


@unittest.skipUnless(
    os.getenv("BIQUOTE_LIVE_INSTRUMENTS") == "1",
    "Set BIQUOTE_LIVE_INSTRUMENTS=1 to verify live Biquote instrument metadata",
)
class LiveInstrumentMetadataTests(unittest.TestCase):
    def test_all_target_instruments_return_complete_tradable_contracts(self):
        symbols = tuple(
            item.strip().upper()
            for item in (os.getenv("BIQUOTE_LIVE_SYMBOLS") or ",".join(TARGET_SYMBOLS)).split(",")
            if item.strip()
        )
        leverage = int(os.getenv("BIQUOTE_LIVE_LEVERAGE") or "100")
        self.assertEqual(len(symbols), len(set(symbols)), "symbol list contains duplicates")
        self.assertTrue(symbols, "at least one symbol is required")

        provider = BiquoteDemoInstrumentProvider(
            base_url=os.getenv("BIQUOTE_BASE_URL", "https://biquote.io"),
            timeout=float(os.getenv("BIQUOTE_HTTP_TIMEOUT_SECONDS", "15")),
        )
        metadata = provider.fetch_many(symbols, leverage=leverage)
        self.assertEqual(tuple(item.instrument.symbol for item in metadata), symbols)

        report = []
        for item in metadata:
            instrument = item.instrument
            self.assertTrue(item.tradable, f"{instrument.symbol} is not tradable")
            self.assertGreater(instrument.contract_size, 0)
            self.assertGreater(instrument.min_volume, 0)
            self.assertGreater(instrument.volume_step, 0)
            self.assertGreaterEqual(instrument.max_volume, instrument.min_volume)
            self.assertGreaterEqual(instrument.digits, 0)
            self.assertGreaterEqual(item.leverage, 1)
            report.append({
                "symbol": instrument.symbol,
                "tradable": item.tradable,
                "source": item.source,
                "contract_size": str(instrument.contract_size),
                "profit_currency": instrument.profit_currency,
                "min_volume": str(instrument.min_volume),
                "volume_step": str(instrument.volume_step),
                "max_volume": str(instrument.max_volume),
                "digits": instrument.digits,
                "leverage": item.leverage,
                "margin_per_lot": str(item.margin_per_lot) if item.margin_per_lot is not None else None,
            })
        print("LIVE_BIQUOTE_INSTRUMENT_METADATA=" + json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
