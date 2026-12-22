"""Proposal-time audience counts shared by storage and public projection.

Never call this with current family data to reconstruct a historical snapshot.
"""


def age_group_counts(member_ids, member_age_groups):
    counts = {'adult': 0, 'elementary': 0, 'preschool': 0}
    for member_id in member_ids:
        age_group = member_age_groups.get(member_id)
        if age_group is None:
            raise ValueError('Verified proposal recipient is missing its proposal-time age group')
        if age_group == 'infant':
            continue
        if age_group not in counts:
            raise ValueError('Verified proposal recipient has an unsupported age group')
        counts[age_group] += 1
    return counts
