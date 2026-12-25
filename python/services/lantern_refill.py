#!/usr/bin/env python3
# Script for Chix's Lantern & Oil Company.
#
# Copyright 2026 Jason Bergmann
# Released under the GNU General Public License, version 2 or later.
#
# Provides workshop lantern refills and portable oil purchases and transfers.

"""Crossfire SAY/APPLY event handlers for the lantern service.

Attach the SAY handler to the workshop service sign; purchased oil bottles
receive an APPLY event. Run directly outside Crossfire for mock-object tests.
Test changes on an isolated server before deployment.
"""
from dataclasses import dataclass

CAPACITY = 1000
FULL_PRICE = {'lantern_unlit': 500, 'lantern2_unlit': 1000}
# Values are denominated in silver; match the native coin archetypes.
COINS = {'silvercoin': 1, 'goldcoin': 10, 'platinacoin': 50,
         'jadecoin': 5000, 'ambercoin': 500000}
PAYMENT_HELP = ('Payment: paid silver, gold, platinum, jade or amberium coins '
                'in main inventory only. Crossfire supplies change.')
# Numeric type constants checked against the installed bindings.
PLAYER, MONEY, LAMP = 1, 36, 82
LOCK_KEY = "chix_lantern_transaction_v1"
CLEAR = "clear"


@dataclass(frozen=True)
class Result:
    status: str
    message: str
    price: int = 0
    missing: int = 0
    diagnostic: str = ""


def validate_fuel(arch, remaining, capacity):
    if arch not in FULL_PRICE:
        raise ValueError('Mark an extinguished standard or bright lantern.')
    if type(capacity) is not int or capacity != CAPACITY:
        raise ValueError('Unsupported lantern capacity.')
    if type(remaining) is not int or not 0 <= remaining <= capacity:
        raise ValueError('Invalid lantern fuel level.')


def quote_refill(arch, remaining, capacity=CAPACITY):
    validate_fuel(arch, remaining, capacity)
    missing = capacity - remaining
    return missing, (FULL_PRICE[arch] * missing + capacity - 1) // capacity


def plan_oil_transfer(arch, remaining, oil_grade, oil_remaining,
                      capacity=CAPACITY):
    validate_fuel(arch, remaining, capacity)
    if oil_grade != arch:
        raise ValueError('Incompatible oil grade.')
    if type(oil_remaining) is not int or not 0 <= oil_remaining <= CAPACITY:
        raise ValueError('Invalid bottle fuel level.')
    moved = min(capacity - remaining, oil_remaining)
    return remaining + moved, oil_remaining - moved


def inspect(player):
    if player is None or player.Type != PLAYER:
        raise ValueError('Only players can request this service.')
    lamp = player.MarkedItem
    if lamp is None:
        raise ValueError('Extinguish your lantern, then mark it in your main inventory.')
    if lamp.Env != player:
        raise ValueError('Move the lantern to your main inventory.')
    if lamp.Type == LAMP and (lamp.Applied or lamp.ArchName in ('lantern_1', 'lantern2_1')):
        raise ValueError('For your safety, extinguish your lantern before refilling, then mark it again.')
    if lamp.Type != LAMP or lamp.ArchName not in FULL_PRICE:
        raise ValueError('Mark one extinguished standard or bright lantern.')
    if lamp.Unpaid or lamp.Quantity != 1:
        raise ValueError('Select one fully purchased, unstacked lantern.')
    fuel = lamp.Food
    missing, price = quote_refill(lamp.ArchName, fuel, lamp.MaxSP)
    return lamp, fuel, missing, price


def direct_money(player):
    """Accept paid native coins of all five denominations in main inventory.

    Validate the archetype, face value, paid status and quantity before the
    native payment call. Pouch-only funding and nonstandard money are
    unsupported; change-making is entirely the server's responsibility.
    """
    total = 0
    item = player.Inventory
    seen = set()
    while item is not None:
        # Crossfire Count is an object identifier.
        tag = item.Count
        if tag in seen:
            raise ValueError('Inventory traversal repeated an object.')
        seen.add(tag)
        if item.Type == MONEY:
            value = COINS.get(item.ArchName)
            if value is None:
                raise ValueError('Only native silver, gold, platinum, jade and amberium '
                                 'coins are accepted; move other currency out of your main inventory.')
            if (item.Value != value or item.Unpaid
                    or type(item.Quantity) is not int or item.Quantity < 1):
                raise ValueError('Use genuine paid native coins with their standard values.')
            total += value * item.Quantity
        item = item.Below
    return total


def coin_text(value):
    platinum, rem = divmod(value, 50)
    gold, silver = divmod(rem, 10)
    return ", ".join(f"{n} {name}" for n, name in
                     ((platinum, "platinum"), (gold, "gold"), (silver, "silver")) if n) or "nothing"


def quote(player):
    try:
        _, fuel, missing, price = inspect(player)
        return Result('quote', f'Fuel: {fuel}/{CAPACITY}. Refill price: {coin_text(price)}.',
                      price, missing)
    except Exception as exc:
        return Result('rejected', str(exc))


def set_marker(player, value):
    # Verify the transaction guard before proceeding.
    player.WriteKey(LOCK_KEY, value, 1)
    if player.ReadKey(LOCK_KEY) != value:
        raise RuntimeError('Transaction marker could not be verified.')


def refill(player):
    """One payment call; retain marker for every uncertain outcome.

    Not crash-atomic. No automatic refund, retry, or coin creation.
    Persistent markers require staff review after uncertain outcomes.
    """
    try:
        lamp, old, missing, price = inspect(player)
        if player.ReadKey(LOCK_KEY) not in (None, '', CLEAR):
            return Result('blocked', 'A previous lantern transaction needs staff review. No new charge.')
        if not missing:
            return Result('full', 'Your lantern is already full. No charge.')
        if direct_money(player) < price:
            return Result('rejected', 'Keep enough ordinary coins in your main inventory.', price, missing)
        before = player.Money
        if type(before) is not int or before < price:
            return Result('rejected', 'Insufficient or invalid available funds.', price, missing)
    except Exception as exc:
        return Result('rejected', str(exc))
    # Write the guard before payment. If this fails, do not charge.
    try:
        set_marker(player, f'pending:{lamp.ArchName}:{old}:{price}:{before}')
    except Exception as exc:
        return Result('review', 'Cannot establish transaction guard. No payment attempted; contact staff.', price, missing, repr(exc))
    try:
        paid = player.PayAmount(price)
        after = player.Money
        if type(after) is not int or after < 0:
            raise RuntimeError('Invalid post-payment balance.')
        if paid == 0 and before == after:
            set_marker(player, CLEAR)
            return Result('rejected', 'Payment declined. No refill.', price, missing)
        if paid != 1 or before - after != price:
            raise RuntimeError(f'Unexpected payment result: {paid!r}; observed debit: {before-after}.')
        current, current_fuel, current_missing, current_price = inspect(player)
        if (current != lamp or current_fuel != old or current_missing != missing
                or current_price != price):
            raise RuntimeError('Selected lantern changed during payment.')
        lamp.Food = CAPACITY
        if lamp.Food != CAPACITY:
            raise RuntimeError('Fuel write could not be verified.')
        set_marker(player, CLEAR)
        return Result('refilled', f'Refilled {missing} fuel units for {coin_text(price)}.', price, missing)
    except Exception as exc:
        return Result('review', 'Transaction uncertain. Do not retry; contact staff.', price, missing, repr(exc))


COMMANDS = {'lantern help', 'lantern price', 'lantern refill'}
HELP = ('EXTINGUISH ALL FLAMES BEFORE REFILLING! '
        'Extinguish your lantern, then mark one purchased, unstacked lantern in your main inventory. '
        'Say "lantern price" for a free quote or "lantern refill" to purchase fuel. '
        + PAYMENT_HELP + ' '
        'Before buying portable oil, close and unapply all containers so the bottle goes into main inventory. '
        'Fuel only: no automatic buying or selling of equipment.')


def report_result(cf, player, action, result):
    """Report a result without affecting transaction state or retrying payment."""
    if result.status in ('rejected', 'blocked', 'review', 'empty'):
        try:
            level = cf.LogError if result.status == 'review' else cf.LogInfo
            # Bound and sanitize messages; player-controlled text cannot forge log lines.
            detail = ' '.join((result.diagnostic or result.message).split())[:500]
            name = ' '.join(str(getattr(player, 'Name', '?')).split())[:100]
            cf.Log(level, f'[Chix Lantern] {action} status={result.status} player={name}: {detail}')
        except Exception:
            # A logging failure must never alter a completed transaction or
            # prevent the player receiving its result.
            pass
    player.Write(result.message)
    return result


def run_event(cf):
    """Handle workshop help, price and refill commands.

    Unrelated messages never perform a transaction.
    """
    message = cf.WhatIsMessage()
    if not isinstance(message, str):
        return None
    command = message.strip().casefold()
    if command not in COMMANDS:
        return None
    player = cf.WhoIsActivator()
    if player is None or player.Type != PLAYER:
        return None
    # Fail closed if the installed module disagrees with our type constants.
    if (cf.Type.PLAYER, cf.Type.MONEY, cf.Type.LAMP) != (PLAYER, MONEY, LAMP):
        report_result(cf, player, command, Result('review', 'Lantern service unavailable: incompatible server API.'))
        return None
    cf.SetReturnValue(1)
    if command == 'lantern help':
        player.Write(HELP)
        return None
    result = quote(player) if command == 'lantern price' else refill(player)
    return report_result(cf, player, command, result)


# Portable oil purchase and application.
OIL_ARCH, OIL_TYPE, OIL_FACE = 'crystalball', 0, 'wbottle_empty.111'
OIL_FILLED_FACE = 'booze.111'
OIL_EMPTY_FACE = 'boozebottle_empty.111'
# Accept all valid paid-bottle faces, including during guarded transfers.
OIL_FACES = frozenset((OIL_FACE, OIL_FILLED_FACE, OIL_EMPTY_FACE))
OIL_WEIGHT = 700
OIL_GRADE = 'chix_lantern_oil_grade_v2'
OIL_SERIAL = 'chix_lantern_oil_serial_v2'
OIL_READY = 'chix_lantern_oil_ready_v2'
OIL_EVENT = 'ChixPortableOilApply'
SERVICE_SCRIPT = '/python/services/lantern_refill.py'
OIL_PRICES = {grade: price * 2 for grade, price in FULL_PRICE.items()}
OIL_LABELS = {'lantern_unlit': 'standard', 'lantern2_unlit': 'bright'}
OIL_COMMANDS = {'lantern oil prices': None,
                'lantern oil buy standard': 'lantern_unlit',
                'lantern oil buy bright': 'lantern2_unlit',
                'lantern oil refresh': None,
                'lantern oil recover display': None}
OIL_ROOMS = {'/chix/scorn_oil_cellar', '/chix/navar_oil_cellar'}


def put_key(obj, key, value):
    obj.WriteKey(key, value, 1)
    if obj.ReadKey(key) != value:
        raise RuntimeError('Could not verify item marker.')


def valid_serial(value):
    return isinstance(value, str) and len(value) == 32 and all(c in '0123456789abcdef' for c in value)


def inspect_oil(player, bottle):
    if player is None or player.Type != PLAYER or bottle is None or bottle.Env != player:
        raise ValueError('Keep the oil bottle in your main inventory.')
    if (bottle.ArchName != OIL_ARCH or bottle.Type != OIL_TYPE or bottle.Face not in OIL_FACES
            or bottle.Unpaid or bottle.Applied or bottle.Quantity != 1 or bottle.Value != 0
            or bottle.Weight != OIL_WEIGHT or bottle.MaxSP != CAPACITY):
        raise ValueError('Select one purchased, unstacked Chix oil bottle.')
    grade, serial = bottle.ReadKey(OIL_GRADE), bottle.ReadKey(OIL_SERIAL)
    if grade not in OIL_PRICES or not valid_serial(serial) or bottle.ReadKey(OIL_READY) != 'paid':
        raise ValueError('This is not a completed Chix oil purchase.')
    event = bottle.Inventory
    if (event is None or event.Env != bottle or event.Below is not None or
            event.ArchName != 'event_apply' or event.Type != 116 or event.Subtype != 1 or
            event.NameSingular != OIL_EVENT or event.Title != 'Python' or event.Slaying != SERVICE_SCRIPT):
        raise ValueError('Oil bottle event is invalid.')
    remaining = bottle.Food
    if type(remaining) is not int or not 0 <= remaining <= CAPACITY:
        raise ValueError('Invalid oil level.')
    return grade, remaining, serial


def oil_presentation(grade, remaining):
    label = OIL_LABELS[grade]
    name = f'Chix {label} lantern oil ({remaining}/{CAPACITY})'
    plural = f'Chix {label} lantern oil bottles ({remaining}/{CAPACITY})'
    description = (f'Remaining oil: {remaining}/{CAPACITY} fuel units. '
                   f'Compatible only with {label} lanterns. '
                   'Extinguish and mark the matching lantern in your main inventory, '
                   'then apply this bottle. May Gaea light your path!\n')
    return name, plural, description


def refresh_oil_display(player, bottle, expected):
    """Presentation only; caller holds transaction guard. Food is authoritative."""
    if inspect_oil(player, bottle) != expected:
        raise RuntimeError('Oil identity or fuel changed before display update.')
    grade, remaining, _ = expected
    name, plural, description = oil_presentation(grade, remaining)
    # Native Message adds a trailing newline if needed. Name also sets
    # plural; set NamePl last. Both name setters notify inventory clients.
    face = OIL_FILLED_FACE if remaining else OIL_EMPTY_FACE
    face_changed = bottle.Face != face
    if face_changed:
        bottle.Face = face
    if bottle.Message != description:
        bottle.Message = description
    if face_changed or bottle.NameSingular != name or bottle.NamePl != plural:
        bottle.Name = name
        bottle.NamePl = plural
    if (bottle.NameSingular != name or bottle.NamePl != plural or
            bottle.Message != description or bottle.Face != face or inspect_oil(player, bottle) != expected):
        raise RuntimeError('Oil display update could not be verified.')


def refresh_existing_oil(player, *, recover=False):
    """Free workshop-only presentation update; exact legacy display guard recovery.

    Only the display-only marker is recoverable here. Never clear a pending
    purchase, refill, fuel transfer, or unknown marker.
    """
    try:
        if player is None or player.Type != PLAYER:
            raise ValueError('Only players can refresh oil displays.')
        marker = player.ReadKey(LOCK_KEY)
        if recover:
            if marker != 'pending:oil-display-refresh':
                return Result('blocked', 'No recoverable display-only transaction. Other pending transactions require staff review.')
        elif marker not in (None, '', CLEAR):
            return Result('blocked', 'A previous lantern transaction needs staff review.')
        item, seen, bottles = player.Inventory, set(), []
        while item is not None:
            if item.Count in seen:
                raise ValueError('Invalid inventory traversal.')
            seen.add(item.Count)
            if item.ArchName == OIL_ARCH:
                try:
                    expected = inspect_oil(player, item)
                except ValueError:
                    pass  # not an admitted paid bottle; never modify it
                else:
                    bottles.append((item, expected))
            item = item.Below
        if not bottles:
            return Result('empty', 'No valid Chix oil bottles in your main inventory.')
        if len({expected[2] for _, expected in bottles}) != len(bottles):
            raise ValueError('Duplicate oil serials; contact staff.')
    except Exception as exc:
        return Result('rejected', str(exc))
    try:
        if player.ReadKey(LOCK_KEY) != marker:
            raise RuntimeError('Transaction marker changed before display update.')
        if not recover:
            set_marker(player, 'pending:oil-display-refresh')
        for item, expected in bottles:
            refresh_oil_display(player, item, expected)
        # Check all admitted objects again before releasing the guard.
        if any(inspect_oil(player, item) != expected for item, expected in bottles):
            raise RuntimeError('Oil identity or fuel changed during display update.')
        if player.ReadKey(LOCK_KEY) != 'pending:oil-display-refresh':
            raise RuntimeError('Transaction marker changed during display update.')
        set_marker(player, CLEAR)
        return Result('refreshed', f'Refreshed {len(bottles)} Chix oil bottle display(s). No charge or fuel change.')
    except Exception as exc:
        return Result('review', 'Oil display update uncertain. Do not retry; contact staff.', diagnostic=repr(exc))


def blank_bottle(cf, serial):
    bottle = cf.CreateObjectByName(OIL_ARCH)
    if (bottle is None or bottle.ArchName != OIL_ARCH or bottle.Type != OIL_TYPE or
            bottle.Env is not None or bottle.Inventory is not None or bottle.Quantity != 1):
        raise RuntimeError('Unexpected bottle base.')
    bottle.Name = 'unfilled Chix oil bottle'
    bottle.Face = OIL_FACE
    bottle.Weight = OIL_WEIGHT
    bottle.Value = 0
    bottle.MaxSP = CAPACITY
    bottle.Food = 0
    bottle.Identified = 1
    put_key(bottle, OIL_SERIAL, serial)
    put_key(bottle, OIL_READY, 'unfilled')
    if (bottle.Food != 0 or bottle.Value != 0 or bottle.MaxSP != CAPACITY or bottle.Weight != OIL_WEIGHT
            or bottle.Face != OIL_FACE or bottle.Unpaid or bottle.Applied or not bottle.Pickable):
        raise RuntimeError('Unexpected blank bottle properties.')
    return bottle


def clear_blank(player, bottle, serial):
    # Only delete the exact inert object made by this transaction. Never delete
    # a paid bottle, another player's object, or an object with children.
    if (bottle.ReadKey(OIL_SERIAL) != serial or bottle.ReadKey(OIL_READY) != 'unfilled' or
            bottle.ReadKey(OIL_GRADE) not in (None, '') or bottle.Food != 0 or bottle.Inventory is not None or
            bottle.Quantity != 1 or bottle.Env not in (None, player) or bottle.Map is not None):
        raise RuntimeError('Cannot safely remove blank bottle.')
    bottle.Remove()


def buy_oil(cf, player, grade):
    """Take inert blank using native weight checks; debit; activate last.

    Not crash-atomic. Uncertain outcomes retain the shared transaction guard.
    No refund, retry, ground delivery, auto-sale or direct inventory insertion.
    """
    from uuid import uuid4
    try:
        if player is None or player.Type != PLAYER or grade not in OIL_PRICES:
            raise ValueError('Invalid oil purchase.')
        price = OIL_PRICES[grade]
        if player.ReadKey(LOCK_KEY) not in (None, '', CLEAR):
            return Result('blocked', 'A previous lantern transaction needs staff review.')
        if player.Container is not None:
            raise ValueError('Close your open container before buying oil.')
        item, seen = player.Inventory, set()
        while item is not None:
            if item.Count in seen:
                raise ValueError('Invalid inventory traversal.')
            seen.add(item.Count)
            if item.Type == 122 and item.Applied:
                raise ValueError('Unapply your containers before buying oil; delivery must be to your main inventory.')
            item = item.Below
        if direct_money(player) < price:
            return Result('rejected', 'Keep enough ordinary coins in your main inventory.', price)
        before = player.Money
        if type(before) is not int or before < price:
            raise ValueError('Insufficient or invalid available funds.')
        serial = uuid4().hex
    except Exception as exc:
        return Result('rejected', str(exc))
    try:
        set_marker(player, f'pending:oil-buy:{grade}:{price}:{before}:{serial}')
        bottle = blank_bottle(cf, serial)
        player.Take(bottle)  # native may return true even when weight check rejects
        if bottle.Env != player:
            if player.Money != before:
                raise RuntimeError('Funds changed during blank delivery.')
            clear_blank(player, bottle, serial)
            set_marker(player, CLEAR)
            return Result('rejected', 'Could not carry the bottle. No charge.', price)
        if (bottle.Quantity != 1 or bottle.ReadKey(OIL_SERIAL) != serial or bottle.Food != 0 or
                bottle.ReadKey(OIL_READY) != 'unfilled' or bottle.Inventory is not None or player.Money != before):
            raise RuntimeError('Blank delivery could not be verified.')
        if direct_money(player) < price:
            clear_blank(player, bottle, serial)
            set_marker(player, CLEAR)
            return Result('rejected', 'Insufficient direct funds. No charge.', price)
        paid = player.PayAmount(price)
        after = player.Money
        if type(after) is not int or after < 0:
            raise RuntimeError('Invalid post-payment balance.')
        if paid == 0 and after == before:
            clear_blank(player, bottle, serial)
            set_marker(player, CLEAR)
            return Result('rejected', 'Payment declined. No oil delivered.', price)
        if paid != 1 or before - after != price:
            raise RuntimeError('Unexpected payment result.')
        if bottle.Env != player or bottle.Quantity != 1 or bottle.Food != 0 or bottle.ReadKey(OIL_SERIAL) != serial:
            raise RuntimeError('Blank changed during payment.')
        # Activate only after exact debit. The connector cannot transfer from a
        # blank or incomplete object even if it is applied after an interruption.
        ev = cf.CreateObjectByName('event_apply')
        if ev is None or ev.Type != 116 or ev.Subtype != 1 or ev.Env is not None:
            raise RuntimeError('Unexpected apply connector.')
        ev.Name = OIL_EVENT
        ev.Title = 'Python'
        ev.Slaying = SERVICE_SCRIPT
        ev = ev.InsertInto(bottle)
        if ev is None or ev.Env != bottle or bottle.Inventory != ev or ev.Below is not None:
            raise RuntimeError('Oil event attachment failed.')
        put_key(bottle, OIL_GRADE, grade)
        bottle.Food = CAPACITY
        if bottle.Food != CAPACITY:
            raise RuntimeError('Oil capacity write failed.')
        put_key(bottle, OIL_READY, 'paid')
        if inspect_oil(player, bottle) != (grade, CAPACITY, serial):
            raise RuntimeError('Oil delivery verification failed.')
        refresh_oil_display(player, bottle, (grade, CAPACITY, serial))
        set_marker(player, CLEAR)
        return Result('purchased', f'Purchased 1000 units of {OIL_LABELS[grade]} oil for {coin_text(price)}. Extinguish and mark your lantern, then apply the bottle.', price)
    except Exception as exc:
        return Result('review', 'Oil purchase uncertain. Do not retry; contact staff.', price, diagnostic=repr(exc))


def apply_oil(player, bottle):
    try:
        lamp, old, _, _ = inspect(player)
        if player.ReadKey(LOCK_KEY) not in (None, '', CLEAR):
            return Result('blocked', 'A previous lantern transaction needs staff review.')
        grade, oil, serial = inspect_oil(player, bottle)
        target, remaining = plan_oil_transfer(lamp.ArchName, old, grade, oil)
        moved = target-old
        if not moved:
            return Result('full' if old == CAPACITY else 'empty',
                          'Lantern is full.' if old == CAPACITY else 'Oil bottle is empty.')
    except Exception as exc:
        return Result('rejected', str(exc))
    try:
        set_marker(player, f'pending:oil-use:{serial}:{old}:{oil}:{moved}')
        if inspect(player)[:2] != (lamp, old) or inspect_oil(player, bottle) != (grade, oil, serial):
            raise RuntimeError('Selected objects changed.')
        bottle.Food = remaining
        if inspect_oil(player, bottle) != (grade, remaining, serial):
            raise RuntimeError('Oil debit could not be verified.')
        if inspect(player)[:2] != (lamp, old) or lamp.ArchName != grade:
            raise RuntimeError('Selected lantern changed.')
        lamp.Food = target
        if inspect(player)[:2] != (lamp, target) or inspect_oil(player, bottle) != (grade, remaining, serial):
            raise RuntimeError('Fuel transfer could not be verified.')
        refresh_oil_display(player, bottle, (grade, remaining, serial))
        set_marker(player, CLEAR)
        return Result('transferred', f'Transferred {moved} fuel units. Bottle: {remaining}/{CAPACITY}.', missing=moved)
    except Exception as exc:
        return Result('review', 'Oil transaction uncertain. Do not retry; contact staff.', diagnostic=repr(exc))


def dispatch_event(cf):
    event = cf.WhatIsEvent()  # actual event connector object, NOT an enum
    if event is None:
        return
    if event.Subtype == 1 and event.NameSingular == OIL_EVENT:
        cf.SetReturnValue(1)  # suppress native apply even on rejection
        p = cf.WhoIsActivator()
        if p is not None and p.Type == PLAYER:
            report_result(cf, p, 'apply oil', apply_oil(p, cf.WhoAmI()))
        return
    if event.Subtype != 6 or event.NameSingular != 'ChixLanternService':
        return
    message = cf.WhatIsMessage()
    command = message.strip().casefold() if isinstance(message, str) else ''
    if command not in OIL_COMMANDS:
        return run_event(cf)
    p, sign = cf.WhoIsActivator(), cf.WhoAmI()
    if p is None or p.Type != PLAYER or sign is None or p.Map is None or sign.Map is None:
        return
    if (sign.ArchName != 'sign' or sign.Map.Path not in OIL_ROOMS or p.Map.Path != sign.Map.Path
            or (sign.X, sign.Y) != (5, 8) or max(abs(p.X-5), abs(p.Y-8)) > 2):
        return
    cf.SetReturnValue(1)
    if (cf.Type.PLAYER, cf.Type.MONEY, cf.Type.LAMP) != (PLAYER, MONEY, LAMP):
        report_result(cf, p, command, Result('review', 'Lantern service unavailable: incompatible server API.'))
        return
    grade = OIL_COMMANDS[command]
    if command == 'lantern oil refresh':
        report_result(cf, p, command, refresh_existing_oil(p))
    elif command == 'lantern oil recover display':
        report_result(cf, p, command, refresh_existing_oil(p, recover=True))
    elif grade is None:
        p.Write('Portable oil: standard 20 platinum; bright 40 platinum. 1000 fuel units per bottle. Say lantern oil buy standard or lantern oil buy bright. Close and unapply containers first. ' + PAYMENT_HELP)
    else:
        report_result(cf, p, command, buy_oil(cf, p, grade))


try:
    import Crossfire as _crossfire
except ModuleNotFoundError as _error:
    if _error.name != 'Crossfire':
        raise
    _crossfire = None

if _crossfire is not None:
    dispatch_event(_crossfire)
elif __name__ == '__main__':
    import unittest
    from types import SimpleNamespace as Obj

    class Player:
        Type = PLAYER
        def __init__(self, fuel=500, balance=1000, direct=1000, arch='lantern_unlit'):
            self.Money = balance
            self.calls = []
            self.keys = {}
            self.messages = []
            self.MarkedItem = Obj(Env=self, Type=LAMP, ArchName=arch,
                                  Applied=0, Unpaid=0, Quantity=1,
                                  Food=fuel, MaxSP=1000)
            self.Inventory = Obj(Type=MONEY, ArchName='silvercoin', Value=1,
                                 Unpaid=0, Quantity=direct, Count=1, Below=None) if direct else None
        def ReadKey(self, key):
            return self.keys.get(key)
        def WriteKey(self, key, value, add):
            self.keys[key] = value
            return 1
        def Write(self, message):
            self.messages.append(message)
        def PayAmount(self, amount):
            self.calls.append(amount)
            self.Money -= amount
            return 1

    class Tests(unittest.TestCase):
        def test_prices(self):
            for arch, price in FULL_PRICE.items():
                for f in range(1001):
                    m, p = quote_refill(arch, f)
                    self.assertEqual(m, 1000-f)
                    self.assertEqual(p, (price*m+999)//1000)
        def test_oil_conservation(self):
            for arch in FULL_PRICE:
                for f in range(1001):
                    for oil in (0,1,249,250,500,999,1000):
                        a,b = plan_oil_transfer(arch,f,arch,oil)
                        self.assertEqual(a+b,f+oil)
                        self.assertEqual(a,min(1000,f+oil))
        def test_quote_no_mutation(self):
            p=Player(); self.assertEqual(quote(p).price,250)
            self.assertEqual((p.Money,p.MarkedItem.Food,p.calls),(1000,500,[]))
        def test_success_and_repeat(self):
            for arch, price in FULL_PRICE.items():
                p=Player(fuel=0,arch=arch); lamp=p.MarkedItem; lamp.custom='preserve'
                self.assertEqual(refill(p).status,'refilled')
                self.assertIs(p.MarkedItem,lamp)
                self.assertEqual((lamp.Food,lamp.custom,p.Money,p.calls),(1000,'preserve',1000-price,[price]))
                self.assertEqual(refill(p).status,'full'); self.assertEqual(p.calls,[price])
        def test_invalid_lamps(self):
            for key,value in [('Env',None),('Applied',1),('Unpaid',1),('Quantity',2),('Type',15),('ArchName','lantern_1'),('Food',-1),('MaxSP',999),('Food',1001)]:
                p=Player(); setattr(p.MarkedItem,key,value)
                self.assertEqual(refill(p).status,'rejected'); self.assertEqual(p.calls,[])
            p=Player(); p.MarkedItem=None; self.assertEqual(refill(p).status,'rejected')
        def test_full(self):
            p=Player(fuel=1000,balance=0,direct=0)
            self.assertEqual(refill(p).status,'full'); self.assertEqual(p.calls,[])
        def test_insufficient_or_nested_only(self):
            for balance,direct in [(10,10),(1000,0),(1000,249),(0,1000)]:
                p=Player(balance=balance,direct=direct)
                self.assertEqual(refill(p).status,'rejected'); self.assertEqual(p.calls,[])
        def test_unusual_currency(self):
            for key,value in [('ArchName','unknowncoin'),('Value',2),('Unpaid',1),('Quantity',0),('Quantity',True)]:
                p=Player(); setattr(p.Inventory,key,value)
                self.assertEqual(refill(p).status,'rejected'); self.assertEqual(p.calls,[])
        def test_declined(self):
            p=Player(); p.PayAmount=lambda amount: 0
            self.assertEqual(refill(p).status,'rejected'); self.assertEqual(p.MarkedItem.Food,500)
        def test_partial_debit_false_success(self):
            p=Player()
            def partial(amount): p.calls.append(amount); p.Money-=1; return 1
            p.PayAmount=partial
            self.assertEqual(refill(p).status,'review'); self.assertEqual(p.MarkedItem.Food,500); self.assertEqual(p.calls,[250])
        def test_changed_selection(self):
            p=Player(); original=p.MarkedItem
            def changed(amount):
                p.Money-=amount; p.MarkedItem=None; return 1
            p.PayAmount=changed
            self.assertEqual(refill(p).status,'review'); self.assertEqual(original.Food,500)
        def test_payment_exception(self):
            p=Player()
            def fail(amount): p.calls.append(amount); p.Money-=amount; raise RuntimeError('simulated')
            p.PayAmount=fail
            self.assertEqual(refill(p).status,'review'); self.assertEqual(p.calls,[250]); self.assertEqual(p.MarkedItem.Food,500)
        def test_setter_failure(self):
            class BrokenLamp(Obj):
                def __setattr__(self,key,value):
                    if key=='Food': raise RuntimeError('simulated setter failure')
                    super().__setattr__(key,value)
            p=Player(); p.MarkedItem=BrokenLamp(**vars(p.MarkedItem))
            self.assertEqual(refill(p).status,'review'); self.assertEqual(p.calls,[250]); self.assertEqual(p.MarkedItem.Food,500)
        def test_review_blocks_second_charge(self):
            p=Player()
            def partial(amount):
                p.calls.append(amount); p.Money -= 1; return 1
            p.PayAmount=partial
            self.assertEqual(refill(p).status,'review')
            self.assertTrue(p.ReadKey(LOCK_KEY).startswith('pending:'))
            self.assertEqual(refill(p).status,'blocked')
            self.assertEqual(p.calls,[250])
            self.assertEqual(quote(p).status,'quote')
        def test_marker_write_failure(self):
            p=Player(); p.WriteKey=lambda *args: 0
            self.assertEqual(refill(p).status,'review')
            self.assertEqual(p.calls,[])
        def test_marker_clear_failure(self):
            p=Player(); original=p.WriteKey
            def write(key,value,add):
                if value == CLEAR: return 0
                return original(key,value,add)
            p.WriteKey=write
            self.assertEqual(refill(p).status,'review')
            self.assertEqual(p.MarkedItem.Food,1000)
            self.assertEqual(refill(p).status,'blocked')
            self.assertEqual(p.calls,[250])
        def test_decline_clears_marker(self):
            p=Player(); p.PayAmount=lambda amount: 0
            self.assertEqual(refill(p).status,'rejected')
            self.assertEqual(p.ReadKey(LOCK_KEY),CLEAR)
        def test_currency_display(self):
            self.assertEqual(coin_text(0),'nothing')
            self.assertEqual(coin_text(61),'1 platinum, 1 gold, 1 silver')
        def test_dialogue(self):
            p=Player(); returns=[]
            cf=Obj(Type=Obj(PLAYER=PLAYER,MONEY=MONEY,LAMP=LAMP),
                   WhoIsActivator=lambda:p, SetReturnValue=returns.append)
            for message in ('hello','refill','lantern refill now',None):
                cf.WhatIsMessage=lambda:message
                self.assertIsNone(run_event(cf))
            self.assertEqual((p.calls,p.messages,returns),([],[],[]))
            for message in ('lantern help',' LANTERN PRICE ','lantern refill','lantern refill'):
                cf.WhatIsMessage=lambda:message
                run_event(cf)
            self.assertEqual(p.calls,[250]); self.assertEqual(returns,[1]*4)
            self.assertEqual(p.MarkedItem.Food,1000)
        def test_fire_safety_messages(self):
            p=Player(); p.MarkedItem.Applied=1
            self.assertIn('extinguish your lantern', quote(p).message)
            self.assertEqual(refill(p).status,'rejected')
            p.MarkedItem.Applied=0; p.MarkedItem.ArchName='lantern2_1'
            self.assertIn('extinguish your lantern', quote(p).message)
            self.assertEqual(refill(p).status,'rejected')
            p.MarkedItem=None
            self.assertIn('then mark',quote(p).message)
            self.assertEqual(refill(p).status,'rejected')
            self.assertEqual(p.calls,[])
            self.assertIn('EXTINGUISH ALL FLAMES',HELP)
        def test_no_item_commerce_commands(self):
            p=Player(); returns=[]
            cf=Obj(Type=Obj(PLAYER=PLAYER,MONEY=MONEY,LAMP=LAMP),
                   WhoIsActivator=lambda:p, SetReturnValue=returns.append)
            for command in ('lantern buy standard','lantern sell','sell lantern','buy lantern'):
                cf.WhatIsMessage=lambda:command
                self.assertIsNone(run_event(cf))
            self.assertEqual((p.calls,p.messages,returns),([],[],[]))
        def test_nonplayer_or_bad_api(self):
            p=Player(); returns=[]
            cf=Obj(Type=Obj(PLAYER=PLAYER,MONEY=MONEY,LAMP=99),
                   WhoIsActivator=lambda:p, SetReturnValue=returns.append,
                   WhatIsMessage=lambda:'lantern refill')
            run_event(cf); self.assertEqual(p.calls,[])
            self.assertEqual(returns,[])
            p.Type=99; run_event(cf); self.assertEqual(len(p.messages),1)
        def test_container_guards_and_currency(self):
            for attr, value in [('Container', Obj()), ('Inventory', Obj(Type=122, Applied=1, Count=2, Below=None))]:
                p = Player(); p.Container = None; setattr(p, attr, value)
                result = buy_oil(None, p, 'lantern_unlit')
                self.assertEqual(result.status, 'rejected')
                self.assertIn('container', result.message)
                self.assertEqual((p.calls, p.keys), ([], {}))
            p = Player(); p.Container = None
            p.Inventory.ArchName = 'unknowncoin'
            result = buy_oil(None, p, 'lantern_unlit')
            self.assertEqual(result.status, 'rejected')
            self.assertIn('jade and amberium', result.message)
            self.assertEqual(p.calls, [])
        def test_five_native_denominations(self):
            for arch, value in COINS.items():
                # Mock PayAmount tests debit admission, not native change-making.
                quantity = (250 + value - 1) // value
                balance = quantity * value
                p = Player(balance=balance)
                p.Inventory.ArchName = arch
                p.Inventory.Value = value
                p.Inventory.Quantity = quantity
                self.assertEqual(direct_money(p), balance)
                self.assertEqual(refill(p).status, 'refilled')
                self.assertEqual((p.calls, p.Money, p.MarkedItem.Food),
                                 ([250], balance - 250, CAPACITY))
        def test_mixed_currency_and_malformed_high_value(self):
            p = Player(balance=sum(COINS.values()))
            item = None
            for tag, (arch, value) in enumerate(COINS.items(), 1):
                item = Obj(Type=MONEY, ArchName=arch, Value=value, Unpaid=0,
                           Quantity=1, Count=tag, Below=item)
            p.Inventory = item
            self.assertEqual(direct_money(p), sum(COINS.values()))
            self.assertEqual(refill(p).status, 'refilled')
            self.assertEqual(p.Money, sum(COINS.values()) - 250)
            for arch in ('jadecoin', 'ambercoin'):
                for field, wrong in [('Value', 1), ('Unpaid', 1), ('Quantity', -1)]:
                    p = Player(balance=COINS[arch])
                    p.Inventory.ArchName, p.Inventory.Value = arch, COINS[arch]
                    setattr(p.Inventory, field, wrong)
                    self.assertEqual(refill(p).status, 'rejected')
                    self.assertEqual(p.calls, [])
        def test_large_currency_partial_debit_guard(self):
            p = Player(balance=COINS['ambercoin'])
            p.Inventory.ArchName = 'ambercoin'
            p.Inventory.Value = COINS['ambercoin']
            p.Inventory.Quantity = 1
            def wrong_debit(amount):
                p.calls.append(amount)
                p.Money -= 500000  # native change missing
                return 1
            p.PayAmount = wrong_debit
            self.assertEqual(refill(p).status, 'review')
            self.assertEqual(p.MarkedItem.Food, 500)
            self.assertEqual(refill(p).status, 'blocked')
            self.assertEqual(p.calls, [250])
        def test_native_failure_logging(self):
            p = Player(); logs = []
            cf = Obj(LogInfo=1, LogError=2, Log=lambda *args: logs.append(args))
            for status in ('rejected', 'blocked', 'review', 'empty', 'refilled', 'full'):
                report_result(cf, p, 'lantern refill', Result(status, 'message', diagnostic='one\ntwo'))
            self.assertEqual([level for level, msg in logs], [1, 1, 2, 1])
            self.assertTrue(all('one two' in msg and '\n' not in msg for _, msg in logs))
            self.assertEqual(len(p.messages), 6)
            cf.Log = lambda *args: (_ for _ in ()).throw(RuntimeError('log failed'))
            report_result(cf, p, 'lantern refill', Result('review', 'still delivered'))
            self.assertEqual(p.messages[-1], 'still delivered')
        def test_event_rejection_logging(self):
            p = Player(); p.Container = Obj(); p.Name = 'Tester'
            p.X, p.Y, p.Map = 5, 8, Obj(Path='/chix/scorn_oil_cellar')
            sign = Obj(ArchName='sign', X=5, Y=8, Map=p.Map)
            logs, returns = [], []
            cf = Obj(Type=Obj(PLAYER=PLAYER, MONEY=MONEY, LAMP=LAMP),
                     LogInfo=1, LogError=2, Log=lambda *args: logs.append(args),
                     WhoIsActivator=lambda:p, WhoAmI=lambda:sign,
                     WhatIsEvent=lambda:Obj(Subtype=6, NameSingular='ChixLanternService'),
                     WhatIsMessage=lambda:'lantern oil buy standard',
                     SetReturnValue=returns.append)
            dispatch_event(cf)
            self.assertEqual(returns, [1])
            self.assertIn('Close your open container', p.messages[-1])
            self.assertEqual(logs[0][0], 1)
            self.assertIn('lantern oil buy standard status=rejected', logs[0][1])
            self.assertEqual((p.calls, p.keys), ([], {}))
        def test_event_review_logging(self):
            p = Player(); logs, returns = [], []
            def partial(amount):
                p.calls.append(amount); p.Money -= 1; return 1
            p.PayAmount = partial
            cf = Obj(Type=Obj(PLAYER=PLAYER, MONEY=MONEY, LAMP=LAMP),
                     LogInfo=1, LogError=2, Log=lambda *args: logs.append(args),
                     WhoIsActivator=lambda:p, WhatIsMessage=lambda:'lantern refill',
                     SetReturnValue=returns.append)
            self.assertEqual(run_event(cf).status, 'review')
            self.assertEqual(logs[0][0], 2)
            self.assertIn('observed debit: 1', logs[0][1])
            self.assertEqual(p.calls, [250])
            self.assertTrue(p.ReadKey(LOCK_KEY).startswith('pending:'))
            self.assertEqual(run_event(cf).status, 'blocked')
            self.assertEqual(p.calls, [250])
    unittest.main(verbosity=2)
