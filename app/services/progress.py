"""What a Nuzlocke run needs for its next rank reward, shown on the profile.

The reward rule lives in sync.apply_rank_rewards: a reward only comes when the Flex rank goes
*above the best one recorded for the run*. Players kept asking why winning back a lost division
gave nothing, so the profile now shows the exact target and how far away it is."""
from app.constants import APEX_TIERS, DIVISION_ORDER, TIER_ORDER, division_value, ladder_score, tier_value

_DIVISIONS = {v: k for k, v in DIVISION_ORDER.items() if k}
_TIERS = {v: k for k, v in TIER_ORDER.items()}


def next_reward(run, flex_tier, flex_rank, flex_lp):
    best_tier = (run.current_tier or 'UNRANKED').upper()
    if best_tier in APEX_TIERS:
        return None
    if best_tier == 'UNRANKED':
        # The first Flex rank counts as a new tier (revive or recruit). If Flex already has a rank,
        # the next sync grants it, so there is nothing to chase.
        if (flex_tier or 'UNRANKED').upper() != 'UNRANKED':
            return None
        return {'kind': 'placement', 'target': None, 'progress': 0, 'behind_lp': 0, 'lp_left': None}
    t, d = tier_value(best_tier), division_value(run.current_rank)
    floor = t * 400 + d * 100
    if d == 3:  # division I: the next step is a new tier
        kind, target = 'tier', _TIERS[t + 1].title() + ('' if _TIERS[t + 1] in APEX_TIERS else ' IV')
    else:
        kind, target = 'division', f'{best_tier.title()} {_DIVISIONS[d + 1]}'
    current = None if (flex_tier or 'UNRANKED').upper() == 'UNRANKED' else ladder_score(flex_tier, flex_rank, flex_lp)
    if current is None:
        return {'kind': kind, 'target': target, 'progress': 0, 'behind_lp': 0, 'lp_left': None}
    return {
        'kind': kind, 'target': target,
        'best': f'{best_tier.title()} {run.current_rank}'.strip(),
        'progress': max(0, min(100, current - floor)),
        'behind_lp': max(0, floor - current),       # LP needed just to get back to the best rank
        'lp_left': max(0, floor + 100 - current),   # LP to the next reward (100 = promotion)
    }
