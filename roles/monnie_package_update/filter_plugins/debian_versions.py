"""Bound notification candidates using Debian's epoch/upstream/revision order."""
from functools import cmp_to_key
import re


def _parts(version):
    epoch, separator, rest = version.partition(':')
    epoch, rest = (int(epoch), rest) if separator else (0, version)
    upstream, separator, revision = rest.rpartition('-')
    return epoch, upstream if separator else rest, revision if separator else '0'


def _order(char):
    if char == '~':
        return -1
    if not char or char.isdigit():
        return 0
    return ord(char) if char.isalpha() else ord(char) + 256


def _compare_part(left, right):
    while left or right:
        while (left and not left[0].isdigit()) or (right and not right[0].isdigit()):
            difference = _order(left[:1]) - _order(right[:1])
            if difference:
                return difference
            left, right = left[1:], right[1:]
        left_digits = re.match(r'[0-9]*', left).group()
        right_digits = re.match(r'[0-9]*', right).group()
        left_number, right_number = left_digits.lstrip('0'), right_digits.lstrip('0')
        if len(left_number) != len(right_number):
            return len(left_number) - len(right_number)
        if left_number != right_number:
            return 1 if left_number > right_number else -1
        left, right = left[len(left_digits):], right[len(right_digits):]
    return 0


def compare(left, right):
    """Compare valid Debian package versions without a subprocess per version."""
    left_epoch, left_upstream, left_revision = _parts(left)
    right_epoch, right_upstream, right_revision = _parts(right)
    return (left_epoch - right_epoch or _compare_part(left_upstream, right_upstream)
            or _compare_part(left_revision, right_revision))


def newer_summary(versions, current, limit=5):
    """Keep display selection independent of inspect.yml's update selection."""
    if versions is None:
        return {'versions': [], 'remaining': 0, 'current_known': bool(current), 'collected': False}
    if not current:
        return {'versions': [], 'remaining': 0, 'current_known': False, 'collected': True}
    newer = sorted((version for version in set(versions) if compare(version, current) > 0),
                   key=cmp_to_key(compare), reverse=True)
    return {'versions': newer[:limit], 'remaining': max(0, len(newer) - limit), 'current_known': True, 'collected': True}


class FilterModule:
    def filters(self):
        return {'monnie_package_update_newer_summary': newer_summary}
