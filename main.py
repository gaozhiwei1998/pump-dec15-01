"""Paper-trading bot for make.fun's Pump.fun 6H Paper Sprint (Dec 15).

Paper money only: 10 SOL traded against a replay of pump.fun
bonding-curve events. Nothing here touches real funds.
Local grade (dev window): +0.0708 SOL, guardrails met, 24 round trips.

How it trades, in one paragraph: most of the money waits for a coin
that has already survived its first ~20 minutes, is still trading
near its high-water mark, and is suddenly being bought hard by a
crowd -- many distinct buyers, almost no selling, the creator still
holding, and a fresh double-digit push in the last hundred slots.
Those breakouts either keep running or die within minutes, so the
exit rules are impatient: bank +45%, cut at -14%, trail once up 25%,
walk away from anything flat after 700 slots, and bail the moment
the order flow flips hard against an underwater position. A second,
deliberately tiny sleeve buys washed-out older coins that are
ticking up off the floor, but only while the count of distinct
coins traded is behind the pace needed for the 20-round-trip
guardrail; it exists to satisfy the guardrail, not to make money.

Everything is deterministic: candidates are ranked by a score with
the mint address as tie-break, and no clock or randomness is read.
The wire protocol (hello / batch / orders) lives in
vendor/makefun_bot.py.
"""

import bisect
import collections
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "vendor"))

import makefun_bot  # noqa: E402

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL
FLOW_SLOTS = 600        # order-flow window, in slots
PUSH_SLOTS = 100        # momentum window, in slots

# Breakout sleeve: the money-maker.
BREAKOUT = {
    "age": (1200, 12000),        # slots since creation
    "real_sol": (5.0, 30.0),     # real quote reserves, SOL
    "max_drawdown": 0.35,        # vs peak virtual reserves, squared
    "push": (0.08, 0.45),        # price move over PUSH_SLOTS
    "min_net_inflow": 1.5,       # SOL, over FLOW_SLOTS
    "max_sell_share": 0.20,      # sells / all flow, by SOL
    "min_buyers": 8,             # distinct buyers in the window
    "max_top_share": 0.45,       # biggest buyer / all buys, lifetime
    "stake_sol": 0.28,
    "min_stake_sol": 0.05,
    "seats": 4,
    "take_profit": 0.45,
    "stop_loss": 0.14,
    "trail_arm": 0.25,
    "trail_giveback": 0.08,
    "flat_slots": 700,
    "flat_ratio": 1.05,
    "max_hold_slots": 6000,
    "flow_flip_sol": -1.0,
}

# Dip sleeve: guardrail insurance at 0.016 SOL a ticket.
DIP = {
    "min_age": 5000,
    "min_since_peak": 2500,
    "real_sol": (3.0, 18.0),
    "drawdown": (0.45, 0.90),
    "push": (0.02, 0.12),
    "min_net_inflow": -0.5,
    "max_sell_share": 0.35,
    "min_unique_buyers": 10,     # lifetime
    "max_top_share": 0.48,
    "stake_sol": 0.016,
    "min_stake_sol": 0.015,
    "seats": 1,
    "take_profit": 0.30,
    "stop_loss": 0.16,
    "trail_arm": 0.22,
    "trail_giveback": 0.10,
    "flat_slots": 1500,
    "flat_ratio": 1.02,
    "max_hold_slots": 12000,
}


class CoinTape:
    """Everything remembered about one coin while it trades."""

    __slots__ = ("born_slot", "creator", "creator_sold", "peak_vq",
                 "peak_slot", "recent", "net_flow", "buy_flow",
                 "sell_flow", "recent_buyers", "vq_history",
                 "lifetime_buyer_vol", "lifetime_buy_sol")

    def __init__(self, slot):
        self.born_slot = slot
        self.creator = None
        self.creator_sold = False
        self.peak_vq = 0
        self.peak_slot = slot
        self.recent = collections.deque()   # (slot, signed SOL, user, is_buy)
        self.net_flow = 0.0
        self.buy_flow = 0.0
        self.sell_flow = 0.0
        self.recent_buyers = collections.Counter()
        self.vq_history = []                # (slot, virtual quote reserves)
        self.lifetime_buyer_vol = collections.Counter()
        self.lifetime_buy_sol = 0.0

    def forget_old_flow(self, slot):
        """Drop flow older than the window, keeping the sums honest."""
        cutoff = slot - FLOW_SLOTS
        while self.recent and self.recent[0][0] <= cutoff:
            _, signed, user, was_buy = self.recent.popleft()
            self.net_flow -= signed
            if was_buy:
                self.buy_flow -= signed
                self.recent_buyers[user] -= 1
                if self.recent_buyers[user] <= 0:
                    del self.recent_buyers[user]
            else:
                self.sell_flow += signed  # signed is negative for sells


tapes = {}          # mint -> CoinTape
positions_meta = {}  # mint -> {"sleeve", "entry_slot", "best_ratio"}
ever_bought = set()  # distinct coins, for the round-trip guardrail
first_slot = None


def absorb_events(batch):
    slot = batch["slot"]
    for event in batch["events"]:
        mint = event["mint"]
        tape = tapes.get(mint)
        if tape is None:
            tape = tapes[mint] = CoinTape(slot)
        if event["event"] == "CreateEvent":
            tape.born_slot = event["slot"]
            tape.creator = event.get("creator")
            tape.peak_vq = max(tape.peak_vq,
                               int(event["virtual_quote_reserves"]))
        elif event["event"] == "TradeEvent":
            vq = int(event["virtual_quote_reserves"])
            if vq > tape.peak_vq:
                tape.peak_vq = vq
                tape.peak_slot = slot
            sol = int(event["sol_amount"]) / LAMPORTS
            is_buy = bool(event["is_buy"])
            if not is_buy and event["user"] == tape.creator:
                tape.creator_sold = True
            signed = sol if is_buy else -sol
            tape.recent.append((slot, signed, event["user"], is_buy))
            tape.net_flow += signed
            if is_buy:
                tape.buy_flow += sol
                tape.recent_buyers[event["user"]] += 1
                tape.lifetime_buyer_vol[event["user"]] += sol
                tape.lifetime_buy_sol += sol
            else:
                tape.sell_flow += sol
            tape.forget_old_flow(slot)
            tape.vq_history.append((slot, vq))
            if len(tape.vq_history) > 3000:
                # Keep one point before the 3000-slot horizon so the
                # momentum lookup always has an anchor.
                cut = bisect.bisect_left(tape.vq_history, (slot - 3000, 0))
                if cut > 1:
                    del tape.vq_history[:cut - 1]


def recent_push(tape, vq_now, slot):
    """Price move over the last PUSH_SLOTS (reserves move as sqrt)."""
    idx = bisect.bisect_right(tape.vq_history,
                              (slot - PUSH_SLOTS, 1 << 62)) - 1
    vq_then = tape.vq_history[idx][1] if idx >= 0 else 30 * LAMPORTS
    if vq_then <= 0:
        return 0.0
    return (vq_now / vq_then) ** 2 - 1.0


def liquidation_ratio(state, mint):
    """What selling everything now would return, per lamport of cost."""
    pos = state.positions[mint]
    curve = state.curves[mint]
    denominator = curve.virtual_token_reserves + pos.token_amount
    if denominator <= 0 or curve.virtual_quote_reserves <= 0:
        # Degenerate curve (drained/malformed replay state): treat the
        # position as worthless so the stop-loss exit fires instead of
        # dividing by zero and crashing the whole batch.
        return 0.0
    gross = (curve.virtual_quote_reserves * pos.token_amount
             / denominator)
    fee_bps = (state.hello["fees"]["protocol_bps_fallback"]
               + state.hello["fees"]["creator_bps_fallback"])
    net = gross * (1 - fee_bps / 10000)
    return net / max(pos.cost_lamports, 1)


def exit_orders(state, batch, orders, pending, free_cash, tx_fee):
    """Append a sell for every position whose exit rule has fired."""
    slot = batch["slot"]
    max_orders = state.hello["caps"]["max_orders_per_batch"]
    for mint in sorted(state.positions):
        if mint in pending or len(orders) >= max_orders:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        meta = positions_meta.setdefault(
            mint, {"sleeve": "BREAKOUT", "entry_slot": slot,
                   "best_ratio": 1.0})
        cfg = BREAKOUT if meta["sleeve"] == "BREAKOUT" else DIP
        ratio = liquidation_ratio(state, mint)
        meta["best_ratio"] = max(meta["best_ratio"], ratio)
        held = slot - meta["entry_slot"]
        tape = tapes.get(mint)
        if tape is not None:
            tape.forget_old_flow(slot)
        flow_flipped = (meta["sleeve"] == "BREAKOUT" and tape is not None
                        and tape.net_flow <= BREAKOUT["flow_flip_sol"]
                        and ratio < 1.0)
        should_exit = (
            ratio >= 1 + cfg["take_profit"]
            or ratio <= 1 - cfg["stop_loss"]
            or (meta["best_ratio"] >= 1 + cfg["trail_arm"]
                and ratio <= meta["best_ratio"] - cfg["trail_giveback"])
            or (held >= cfg["flat_slots"] and ratio < cfg["flat_ratio"])
            or held >= cfg["max_hold_slots"]
            or flow_flipped)
        if should_exit:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount":
                               state.positions[mint].token_amount,
                           "max_slippage_bps": 10000})
            pending.add(mint)
            free_cash -= tx_fee
    return free_cash


def score_candidates(state, batch, pending, held_by_sleeve, dip_seats,
                     dip_open):
    """Rank this batch's buyable coins; best score first."""
    slot = batch["slot"]
    found = []
    seen = set()
    for event in batch["events"]:
        if event["event"] != "TradeEvent" or not event["is_buy"]:
            continue
        mint = event["mint"]
        if (mint in seen or mint in state.positions or mint in pending
                or mint in ever_bought):
            continue
        seen.add(mint)
        curve = state.curves.get(mint)
        tape = tapes.get(mint)
        if curve is None or curve.complete or tape is None:
            continue
        tape.forget_old_flow(slot)
        real_sol = curve.real_quote_reserves / LAMPORTS
        age = slot - tape.born_slot
        vq = curve.virtual_quote_reserves
        drawdown = 1 - (vq / tape.peak_vq) ** 2 if tape.peak_vq > 0 else 0.0
        flow_total = tape.buy_flow + tape.sell_flow
        sell_share = tape.sell_flow / flow_total if flow_total > 0 else 0.0
        push = recent_push(tape, vq, slot)
        top_share = (max(tape.lifetime_buyer_vol.values())
                     / tape.lifetime_buy_sol
                     if tape.lifetime_buy_sol > 0 else 1.0)

        b = BREAKOUT
        if (b["age"][0] <= age <= b["age"][1]
                and b["real_sol"][0] <= real_sol <= b["real_sol"][1]
                and drawdown <= b["max_drawdown"]
                and not tape.creator_sold
                and b["push"][0] <= push <= b["push"][1]
                and tape.net_flow >= b["min_net_inflow"]
                and sell_share <= b["max_sell_share"]
                and len(tape.recent_buyers) >= b["min_buyers"]
                and top_share <= b["max_top_share"]
                and held_by_sleeve["BREAKOUT"] < b["seats"]):
            score = (100 + min(tape.net_flow, 8.0) * 6 + push * 40
                     + len(tape.recent_buyers) / 4.0)
            found.append((score, mint, "BREAKOUT"))
            continue

        d = DIP
        if (dip_open and age >= d["min_age"]
                and slot - tape.peak_slot >= d["min_since_peak"]
                and d["real_sol"][0] <= real_sol <= d["real_sol"][1]
                and d["drawdown"][0] <= drawdown <= d["drawdown"][1]
                and d["push"][0] <= push <= d["push"][1]
                and tape.net_flow >= d["min_net_inflow"]
                and sell_share <= d["max_sell_share"]
                and len(tape.lifetime_buyer_vol) >= d["min_unique_buyers"]
                and top_share <= d["max_top_share"]
                and held_by_sleeve["DIP"] < dip_seats):
            found.append((50 + push * 20 + drawdown * 10, mint, "DIP"))

    found.sort(key=lambda item: (-item[0], item[1]))
    return found


def on_batch(state, batch):
    global first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    absorb_events(batch)

    # A rejected buy frees the coin to be considered again later.
    for fill in batch["fills"]:
        if fill["status"] == "rejected" and fill["mint"] not in state.positions:
            positions_meta.pop(fill["mint"], None)
            ever_bought.discard(fill["mint"])
    for mint in list(positions_meta):
        if mint not in state.positions and mint not in ever_bought:
            positions_meta.pop(mint, None)

    caps = state.hello["caps"]
    tx_fee = state.tx_fee_lamports()
    free_cash = state.free_cash_lamports()
    pending = {p.order["mint"] for p in state.pending.values()}
    orders = []

    free_cash = exit_orders(state, batch, orders, pending, free_cash, tx_fee)

    committed = state.committed_position_count() + sum(
        1 for o in orders
        if o["side"] == "buy" and o["mint"] not in state.positions)
    seats_free = caps["max_open_positions"] - committed
    if seats_free <= 0 or len(orders) >= caps["max_orders_per_batch"]:
        return orders

    held_by_sleeve = collections.Counter(
        positions_meta[m]["sleeve"]
        for m in state.positions if m in positions_meta)
    elapsed = slot - first_slot
    # Behind pace late in the window: give the dip sleeve a second seat.
    dip_seats = DIP["seats"] + (1 if elapsed > 25000
                                and len(ever_bought) < 12 else 0)
    pace_target = min(28.0, 5.0 + 26.0 * elapsed / 65000.0)
    dip_open = len(ever_bought) < pace_target

    for _score, mint, sleeve in score_candidates(
            state, batch, pending, held_by_sleeve, dip_seats, dip_open):
        if seats_free <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            break
        cfg = BREAKOUT if sleeve == "BREAKOUT" else DIP
        seat_limit = BREAKOUT["seats"] if sleeve == "BREAKOUT" else dip_seats
        if held_by_sleeve[sleeve] >= seat_limit:
            continue
        amount = min(state.max_buy_lamports(mint),
                     int(cfg["stake_sol"] * LAMPORTS))
        if amount < int(cfg["min_stake_sol"] * LAMPORTS):
            continue
        if free_cash < amount + tx_fee:
            continue
        orders.append({"side": "buy", "mint": mint,
                       "quote_lamports": amount,
                       "max_slippage_bps": 3000})
        pending.add(mint)
        positions_meta[mint] = {"sleeve": sleeve, "entry_slot": slot,
                                "best_ratio": 1.0}
        ever_bought.add(mint)
        held_by_sleeve[sleeve] += 1
        seats_free -= 1
        free_cash -= amount + tx_fee
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
