"""P7 topics and the mapping of their one new message to an event (P7 spec 7.1, Appendix A).

``build_topics_p7`` extends the P6 topics; ``TopicsP7.make_mapper`` makes the mapper that knows the new command. The P5
``build_topics_p5``/``TopicMapperP5`` and the P6 ``build_topics_p6``/``TopicMapperP6`` are untouched, so a P5 setup subscribes
to the same 30 topics and a P6 setup to the same 34 as before.

Three topics are new, all on the learner device and none of them per zone or per night:

- ``radar_zones/learner/export_tuning``   ``PRESS``                    command, the button 'Export tuning data' (input)
- ``radar_zones/learner/tuning``          ``none`` or ``<n> nights``   retained, the diagnostic sensor 'Tuning data'
- ``radar_zones/learner/tuning/export``   one JSON document            NOT retained, the pooled counts record (spec 4.8)
- ``radar_zones/learner/export_debug``    ``PRESS``                    command, the button 'Export debug data' (input, 0.7.2)
- ``radar_zones/learner/daily_export``    ``ON`` / ``OFF``             retained, the switch 'Daily export' (0.7.3); its command topic is ``.../daily_export/set``
                                                                      (input, ``SettingSwitch("daily_export")``, the persistent setting of the core)

Only the first is an input (0.7.2 adds the command ``export_debug``, 0.7.3 the switch's ``set``): 34 + 3 = 37 subscriptions (QoS 1). Each is a command topic, so a retained message on it is ignored
and deleted like the other commands of the app (an export must never be started by a message that was left on the broker).
The export topic is published once per press and never retained: nothing of the tuning data stays on the broker.
"""
from __future__ import annotations

from dataclasses import dataclass, fields

from .topics_p6 import TopicMapperP6, TopicsP6, build_topics_p6, parse_press

__all__ = ["ExportTuningPress", "ExportDebugPress", "TopicsP7", "TopicMapperP7", "build_topics_p7", "LEARNER_BASE"]

LEARNER_BASE = "radar_zones/learner"


@dataclass(frozen=True)
class ExportTuningPress:
    """The button 'Export tuning data' was pressed (a shell event: it is answered by the layer, the core never sees it)."""
    recv_ms: int


@dataclass(frozen=True)
class ExportDebugPress:
    """The button 'Export debug data' was pressed (0.7.2; a shell event, answered by the layer)."""
    recv_ms: int


@dataclass(frozen=True)
class TopicsP7(TopicsP6):
    learner_export_tuning: str              # input (command), not retained
    learner_tuning: str                     # output, retained: ``none`` or ``<n> nights``
    learner_tuning_export: str              # output, NOT retained: the pooled record
    learner_export_debug: str               # input (command), not retained (0.7.2)
    learner_daily_export: str               # output, retained: the switch 'Daily export' (ON/OFF, 0.7.3)
    learner_daily_export_set: str           # input (command), not retained: ``SettingSwitch("daily_export")`` (0.7.3)

    # ------------------------------------------------------------ subscriptions
    def _p7_inputs(self) -> tuple:
        return (self.learner_export_tuning, self.learner_export_debug, self.learner_daily_export_set)

    def subscriptions(self) -> list:
        """The 34 of P6, then the three commands of P7 (0.7.2: the debug export is the second; 0.7.3: the 'Daily export' switch is
        the third), QoS 1: 37 topics."""
        return super().subscriptions() + [(topic, 1) for topic in self._p7_inputs()]

    def command_topics(self) -> tuple:
        """The 21 of P6, the two export commands and the 'Daily export' switch (24): a retained message on one is ignored and
        deleted."""
        return super().command_topics() + self._p7_inputs()

    def make_mapper(self) -> "TopicMapperP7":
        return TopicMapperP7(self)


def build_topics_p7(settings) -> TopicsP7:
    base = build_topics_p6(settings)
    return TopicsP7(**{f.name: getattr(base, f.name) for f in fields(base)},
                    learner_export_tuning=f"{LEARNER_BASE}/export_tuning",
                    learner_tuning=f"{LEARNER_BASE}/tuning",
                    learner_tuning_export=f"{LEARNER_BASE}/tuning/export",
                    learner_export_debug=f"{LEARNER_BASE}/export_debug",
                    learner_daily_export=f"{LEARNER_BASE}/daily_export",
                    learner_daily_export_set=f"{LEARNER_BASE}/daily_export/set")


class TopicMapperP7(TopicMapperP6):
    """The P6 mapper plus the export command; everything else is handled by the P6, P5, P4 and P3 code unchanged."""

    def __init__(self, topics: TopicsP7) -> None:
        super().__init__(topics)
        self._commands = frozenset(topics.command_topics())
        self._handlers[topics.learner_export_tuning] = self._export
        self._handlers[topics.learner_export_debug] = self._export_debug
        self._handlers[topics.learner_daily_export_set] = lambda p, ms: self._setting("daily_export", p, ms)

    # ``map`` is inherited: the P6 mapper passes a topic that is not a zone topic to the P5 mapper, whose handler table does
    # the rest (the 256-byte cap, the retained-command rule, the echo of the app's own clear)

    def _export(self, payload, recv_ms):
        return [ExportTuningPress(recv_ms)] if parse_press(payload) else self._ignored()

    def _export_debug(self, payload, recv_ms):
        return [ExportDebugPress(recv_ms)] if parse_press(payload) else self._ignored()
