"""Adapter lookup: (pipeline_id, module_id) -> Adapter. HRV keeps its original runner in api.py."""
from __future__ import annotations

from .adapter_base import Adapter
from . import biomarkers, breathing, cardio, eda, emg, ppg, checkin, competition, environment, injury, nutrition, endurance, gait, lactate, recovery, session_fuel, sleep_study, sprint, strength, training_form, vo2

ADAPTERS: dict[tuple[str, str], Adapter] = {}


def register(adapter: Adapter) -> Adapter:
    ADAPTERS[(adapter.pipeline_id, adapter.module_id)] = adapter
    return adapter


for _a in (vo2.ADAPTER, lactate.ADAPTER, cardio.ADAPTER, biomarkers.ADAPTER, gait.ADAPTER, *training_form.ADAPTERS, strength.ADAPTER,
           sprint.ADAPTER, endurance.ADAPTER, *recovery.ADAPTERS, sleep_study.ADAPTER, checkin.ADAPTER, nutrition.ADAPTER, session_fuel.ADAPTER, environment.ADAPTER, *injury.ADAPTERS, competition.ADAPTER,
           ppg.ADAPTER, breathing.ADAPTER, emg.ADAPTER, eda.ADAPTER):
    register(_a)


def get(pipeline_id: str, module_id: str) -> Adapter | None:
    return ADAPTERS.get((pipeline_id, module_id))
