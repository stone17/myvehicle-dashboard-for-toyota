# app/units.py
from typing import Optional


class UnitConverter:
    """Centralized unit conversion constants and helper methods."""

    KM_TO_MI: float = 0.621371
    MPG_US_FACTOR: float = 235.214
    MPG_UK_FACTOR: float = 282.481

    @classmethod
    def km_to_mi(cls, km: Optional[float]) -> Optional[float]:
        if km is None:
            return None
        return km * cls.KM_TO_MI

    @classmethod
    def l100km_to_mpg_us(cls, l100km: Optional[float]) -> float:
        if not l100km or l100km <= 0:
            return 0.0
        return cls.MPG_US_FACTOR / l100km

    @classmethod
    def l100km_to_mpg_uk(cls, l100km: Optional[float]) -> float:
        if not l100km or l100km <= 0:
            return 0.0
        return cls.MPG_UK_FACTOR / l100km

    @classmethod
    def convert_consumption(cls, l100km: Optional[float], unit_system: str) -> Optional[float]:
        if l100km is None:
            return None
        if not unit_system.startswith("imperial"):
            return l100km
        if l100km <= 0:
            return 0.0
        if unit_system == "imperial_uk":
            return cls.l100km_to_mpg_uk(l100km)
        return cls.l100km_to_mpg_us(l100km)

    @staticmethod
    def _round(val: float, round_digits: Optional[int]) -> float:
        if round_digits is None:
            return val
        return round(val) if round_digits == 0 else round(val, round_digits)

    @classmethod
    def convert_temperature(
        cls, temp_c: Optional[float], unit_system: str, round_digits: Optional[int] = None
    ) -> Optional[float]:
        """°C for metric/imperial_uk, °F for imperial_us; 0.0 and negative values are preserved."""
        if temp_c is None:
            return None
        val = float(temp_c) * 9.0 / 5.0 + 32.0 if unit_system == "imperial_us" else float(temp_c)
        return cls._round(val, round_digits)

    @classmethod
    def convert_distance(cls, km: Optional[float], unit_system: str, round_digits: Optional[int] = None) -> Optional[float]:
        if km is None:
            return None
        val = km * cls.KM_TO_MI if unit_system.startswith("imperial") else km
        return cls._round(val, round_digits)
