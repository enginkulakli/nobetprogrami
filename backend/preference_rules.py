"""Eski monkey-patch modülü devre dışı bırakıldı.

Tüm nöbet kuralları artık `engine/` paketi (Google OR-Tools CP-SAT) içinde
merkezi ve tutarlı biçimde yönetilmektedir.
"""
from __future__ import annotations


def install_preference_rules() -> None:
    """No-op: geriye dönük içe aktarma uyumluluğu için tutulur."""
    return None
