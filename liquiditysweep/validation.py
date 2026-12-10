
from __future__ import annotations

import csv
import math
from collections import defaultdict
from operator import index
from pathlib import Path
from statistics import mean

from liquiditysweep.market_structure import (
    TIMEFRAMES,
    DEFAULT_DATABASE,
    load_candles,
    analyze_market_structure,
)


HORIZONS = (5, 10, 20)
TARGET_R_MULTIPLES = (1.0, 1.5, 2.0)
OUTPUT_FILE = Path("data/sweep_validation.csv")





def evaluate_sweep(candles, event, event_index):
    """
    Evaluate a sweep using bid/ask-aware prices.

    MFE and MAE measure the entire observation window.
    Target/stop outcomes are measured separately.
    """

    sweep_candle = candles[event_index]

    if event.direction == "bullish":
        entry = sweep_candle.ask_close
        stop = sweep_candle.low
        risk = entry - stop

    elif event.direction == "bearish":
        entry = sweep_candle.close
        stop = sweep_candle.ask_high
        risk = stop - entry

    else:
        return None

    if risk <= 0:
        return None

    result = {
        "timestamp_ms": event.timestamp_ms,
        "direction": event.direction,
        "quality": event.quality or "unclassified",
        "entry": entry,
        "stop": stop,
        "risk": risk,
        "entry_spread": (
            sweep_candle.ask_close - sweep_candle.close
        ),
        "bars_available": len(candles) - event_index - 1,
    }

    future = candles[
        event_index + 1:
        event_index + 1 + max(HORIZONS)
    ]

    for horizon in HORIZONS:
        bars = future[:horizon]

        if len(bars) < horizon:
            result[f"mfe_{horizon}_r"] = None
            result[f"mae_{horizon}_r"] = None

            for rr in TARGET_R_MULTIPLES:
                label = str(rr).replace(".", "_")
                result[f"outcome_{label}r_{horizon}"] = "incomplete"

            continue

        # Full-window price excursion.
        if event.direction == "bullish":
            favourable_prices = [
                bar.high for bar in bars
            ]
            adverse_prices = [
                bar.low for bar in bars
            ]

            mfe = max(favourable_prices) - entry
            mae = entry - min(adverse_prices)

        else:
            favourable_prices = [
                bar.ask_low for bar in bars
            ]
            adverse_prices = [
                bar.ask_high for bar in bars
            ]

            mfe = entry - min(favourable_prices)
            mae = max(adverse_prices) - entry

        result[f"mfe_{horizon}_r"] = max(0.0, mfe / risk)
        result[f"mae_{horizon}_r"] = max(0.0, mae / risk)

        # Independent target/stop outcome for each R multiple.
        for rr in TARGET_R_MULTIPLES:
            target = (
                entry + risk * rr
                if event.direction == "bullish"
                else entry - risk * rr
            )

            outcome = "neither"

            for bar in bars:

                if event.direction == "bullish":
                    stop_hit = bar.low <= stop
                    target_hit = bar.high >= target

                else:
                    stop_hit = bar.ask_high >= stop
                    target_hit = bar.ask_low <= target

                # OHLC cannot reveal which level was hit first
                # within the same candle. Count conservatively.
                if stop_hit and target_hit:
                    outcome = "stop_first_ambiguous"
                    break

                elif stop_hit:
                    outcome = "stop_first"
                    break

                elif target_hit:
                    outcome = "target_first"
                    break

            label = str(rr).replace(".", "_")
            result[f"outcome_{label}r_{horizon}"] = outcome

    return result



def collect_sweeps(db_path=DEFAULT_DATABASE):
    """Evaluate sweeps with chronological development/holdout splits."""

    all_results = []

    for timeframe in ("H4", "H1", "M15", "M5"):
        candles = load_candles(
            timeframe,
            db_path=db_path,
            completed_only=True,
        )

        if not candles:
            print(f"{timeframe}: No candles found.")
            continue

        structure = analyze_market_structure(candles, timeframe)

        timestamp_to_index = {
            candle.timestamp_ms: index
            for index, candle in enumerate(candles)
        }

        events = [
            event for event in structure.events
            if event.event == "liquidity_sweep"
        ]

        events.sort(key=lambda event: event.timestamp_ms)

        split_index = int(len(candles) * 0.70)

        timeframe_results = []

        for event in events:
            index = timestamp_to_index.get(event.timestamp_ms)

            if index is None:
                continue
            # Do not let development outcomes cross into holdout data.
            if (
                index < split_index
                and index + max(HORIZONS) >= split_index
                ):
                continue

            result = evaluate_sweep(candles, event, index)

            if result is None:
                continue

            result["timeframe"] = timeframe
            result["level"] = event.level
            result["displacement"] = event.displacement
            result["penetration_atr"] = event.penetration_atr
            result["reclaim_atr"] = event.reclaim_atr

            result["data_split"] = (
                "development" if index < split_index
                else "holdout"
            )

            timeframe_results.append((index, result))

        # Select non-overlapping events independently
        # inside development and holdout.
        next_allowed_index = {
            "development": -1,
            "holdout": -1,
        }

        for index, result in timeframe_results:
            split = result["data_split"]

            independent = (
                index >= next_allowed_index[split]
            )

            result["non_overlapping_20"] = independent

            if independent:
                next_allowed_index[split] = index + 20

            all_results.append(result)

        development_count = sum(
            result["data_split"] == "development"
            for _, result in timeframe_results
        )

        holdout_count = sum(
            result["data_split"] == "holdout"
            for _, result in timeframe_results
        )

        print(
            f"{timeframe}: "
            f"{len(timeframe_results)} sweeps | "
            f"Development={development_count} | "
            f"Holdout={holdout_count}"
        )

    return all_results


def write_csv(results, output_file=OUTPUT_FILE):
    output_file.parent.mkdir(parents=True, exist_ok=True)

    if not results:
        print("No sweep results available.")
        return

    fields = list(results[0].keys())

    with output_file.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(results)

    print(f"\nDetailed results saved to: {output_file}")


def wilson_interval(successes, total, z=1.96):
    """Calculate a 95% Wilson confidence interval."""

    if total == 0:
        return None, None

    p = successes / total
    denominator = 1 + (z * z / total)

    centre = (
        p + (z * z / (2 * total))
    ) / denominator

    margin = (
        z
        * math.sqrt(
            (p * (1 - p) / total)
            + (z * z / (4 * total * total))
        )
        / denominator
    )

    return (
        max(0.0, centre - margin),
        min(1.0, centre + margin),
    )



def summarize(results):
    """Report chronological validation results."""

    groups = defaultdict(list)

    for result in results:
        key = (
            result["data_split"],
            result["timeframe"],
            result["direction"],
            result["quality"],
        )
        groups[key].append(result)

    print("\nCHRONOLOGICAL SWEEP VALIDATION")
    print("=" * 100)

    for split in ("development", "holdout"):
        print(f"\n{'=' * 35} {split.upper()} {'=' * 35}")

        for timeframe in ("H4", "H1", "M15", "M5"):
            for direction in ("bullish", "bearish"):
                for quality in ("weak", "moderate", "strong"):

                    key = (
                        split,
                        timeframe,
                        direction,
                        quality,
                    )

                    items = groups.get(key, [])

                    if not items:
                        continue

                    independent = [
                        item for item in items
                        if item["non_overlapping_20"]
                    ]

                    print(
                        f"\n{timeframe} | {direction.upper()} | "
                        f"{quality.upper()}"
                    )

                    print(
                        f"Signals={len(items)} | "
                        f"Non-overlapping={len(independent)}"
                    )

                    for horizon in HORIZONS:

                        valid = [
                            item for item in independent
                            if item[f"mfe_{horizon}_r"] is not None
                            and item[f"mae_{horizon}_r"] is not None
                        ]

                        if not valid:
                            print(
                                f"{horizon} candles: "
                                "Insufficient observations"
                            )
                            continue

                        mfe_values = [
                            item[f"mfe_{horizon}_r"]
                            for item in valid
                        ]

                        mae_values = [
                            item[f"mae_{horizon}_r"]
                            for item in valid
                        ]

                        print(
                            f"\n{horizon} candles | N={len(valid)} | "
                            f"Full-window MFE={mean(mfe_values):.2f}R | "
                            f"Full-window MAE={mean(mae_values):.2f}R"
                        )

                        for rr in TARGET_R_MULTIPLES:

                            label = str(rr).replace(".", "_")
                            outcome_key = (
                                f"outcome_{label}r_{horizon}"
                            )

                            target_first = sum(
                                item[outcome_key] == "target_first"
                                for item in valid
                            )

                            confirmed_stop = sum(
                                item[outcome_key] == "stop_first"
                                for item in valid
                            )

                            ambiguous = sum(
                                item[outcome_key]
                                == "stop_first_ambiguous"
                                for item in valid
                            )

                            neither = sum(
                                item[outcome_key] == "neither"
                                for item in valid
                            )

                            count = len(valid)

                            lower, upper = wilson_interval(
                                target_first,
                                count,
                            )

                            print(
                                f"  Target {rr:.1f}R | "
                                f"Target first={target_first / count:.1%} "
                                f"(95% CI {lower:.1%}-{upper:.1%}) | "
                                f"Confirmed stop={confirmed_stop / count:.1%} | "
                                f"Ambiguous={ambiguous / count:.1%} | "
                                f"Neither={neither / count:.1%}"
                            )


def main():
    print("LIQUIDITY SWEEP HISTORICAL VALIDATION")
    print("=" * 55)

    results = collect_sweeps()

    print(f"\nTotal evaluated sweeps: {len(results)}")

    write_csv(results)
    summarize(results)


if __name__ == "__main__":
    main()
