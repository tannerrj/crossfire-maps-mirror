# Script for Chix's Lantern & Oil Company attendants.
#
# Copyright 2026 Jason Bergmann
# Released under the GNU General Public License, version 2 or later.
#
# Provides informational dialogue and bounded patrols.

"""Informational NPC dialogue and bounded patrol."""
ROOMS = {'/chix/scorn_oil_cellar': "Chix's Scorn attendant",
         '/chix/navar_oil_cellar': "Chix's Navar attendant"}
PATROL_KEY = 'chix_staff_patrol_v1'
DIALOGUE = {
    'hello': "Welcome to Chix's Lantern & Oil Company! May Gaea light your path!",
    'refill': 'Visit our workshop through the doorway. Say lantern price or lantern refill by the service sign.',
    'oil': 'Portable oil is available at the workshop: standard or bright. Extinguish and mark your lantern, then apply the matching bottle.',
    'prices': 'A full workshop refill is 10 platinum standard or 20 platinum bright. Portable bottles hold 1000 units and cost 20 or 40 platinum respectively.',
    'help': 'Extinguish and mark one purchased lantern in your main inventory. Pay with silver, gold, platinum, jade or amberium in main inventory. Close and unapply containers before buying oil; see the workshop sign.',
    'gaea': 'May Gaea guide your travels and illuminate your path!',
}


def staff_here(staff):
    return (staff is not None and staff.Map is not None and
            ROOMS.get(staff.Map.Path) == staff.NameSingular)


def patrol(staff):
    # No random wandering: the only intentional moves are along row 1,
    # between x=1 and x=4. Stop if externally displaced; no teleport.
    if not staff_here(staff) or staff.Y != 1 or not 1 <= staff.X <= 4:
        return
    direction = staff.ReadKey(PATROL_KEY)
    if staff.X == 1:
        direction = 'east'
    elif staff.X == 4:
        direction = 'west'
    elif direction not in ('east', 'west'):
        direction = 'east'
    staff.WriteKey(PATROL_KEY, direction, 1)
    if staff.ReadKey(PATROL_KEY) == direction:
        staff.Move(3 if direction == 'east' else 7)


def run_event(cf):
    event = cf.WhatIsEvent()
    if event is None:
        return
    if event.Subtype == 8 and event.NameSingular == 'ChixStaffPatrol':
        # Prevent ordinary monster behavior; native stand_still/no_attack
        # also apply if this script cannot be run.
        cf.SetReturnValue(1)
        patrol(cf.WhoAmI())
    elif event.Subtype == 6 and event.NameSingular == 'ChixStaffTalk':
        staff, player = cf.WhoAmI(), cf.WhoIsActivator()
        if not staff_here(staff) or player is None or player.Type != 1:
            return
        message = cf.WhatIsMessage()
        if not isinstance(message, str):
            return
        answer = DIALOGUE.get(message.strip().casefold().rstrip('?!.,'))
        if answer:
            cf.SetReturnValue(1)
            player.Write(staff.NameSingular + ': ' + answer)

try:
    import Crossfire as _crossfire
except ModuleNotFoundError as exc:
    if exc.name != 'Crossfire':
        raise
    _crossfire = None
if _crossfire is not None:
    run_event(_crossfire)
