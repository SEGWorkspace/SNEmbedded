"""Target profiles and analysis settings."""
from __future__ import annotations

import fnmatch
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

PROFILE_DIR = Path(__file__).resolve().parent.parent / "profiles"


@dataclass
class Profile:
    name: str = "ARM Cortex-M (32-bit)"
    triple: str = "thumbv7em-none-eabi"
    word_size: int = 4
    stack_frame_overhead: int = 8      # saved registers + return address per call
    isr_stack_overhead: int = 32       # exception frame pushed by hardware
    ram_budget: int = 0                # bytes, 0 = not checked
    flash_budget: int = 0
    stack_budget: int = 4096
    defines: list[str] = field(default_factory=list)
    include_paths: list[str] = field(default_factory=list)
    isr_patterns: list[str] = field(default_factory=lambda: ["*_IRQHandler", "*_Handler", "*_Isr", "*_ISR", "ISR_*"])
    entry_points: list[str] = field(default_factory=lambda: ["main"])
    critical_enter: list[str] = field(default_factory=lambda: ["__disable_irq", "SuspendAllInterrupts",
                                                               "DisableAllInterrupts", "SchM_Enter_*"])
    complexity_threshold: int = 15
    # timing hints (TIM rules): a rough cost model, not a WCET tool
    cpu_mhz: float = 100.0
    cycles_per_statement: float = 4.0
    isr_budget_us: float = 50.0        # longest acceptable ISR run time, 0 = not checked
    task_budget_us: float = 0.0        # longest acceptable run of one task activation, 0 = not checked
    flash_wait_states: int = 0         # extra cycles per memory access in the WCET model (wcet.py)
    # RTOS / multicore: lock functions that protect data between tasks or cores
    lock_enter: list[str] = field(default_factory=lambda: ["GetSpinlock", "TryToGetSpinlock", "GetResource",
                                                           "xSemaphoreTake*", "osMutexAcquire", "pthread_mutex_lock",
                                                           "Spinlock_Lock*", "vTaskSuspendAll"])
    lock_exit: list[str] = field(default_factory=lambda: ["ReleaseSpinlock", "ReleaseResource", "xSemaphoreGive*",
                                                          "osMutexRelease", "pthread_mutex_unlock", "Spinlock_Unlock*",
                                                          "xTaskResumeAll", "ResumeAllInterrupts", "EnableAllInterrupts",
                                                          "ResumeOSInterrupts", "__enable_irq", "SchM_Exit_*",
                                                          "ExitCritical*", "taskEXIT_CRITICAL*", "portEXIT_CRITICAL*"])
    # security (SEC rules): functions whose parameters carry untrusted data, and calls that return it
    taint_entries: list[str] = field(default_factory=lambda: ["*_RxIndication*", "*RxIndication", "Dcm_*Request*",
                                                              "*_Callout", "*_RxCallout", "*_CopyRxData",
                                                              "*_StartOfReception", "*_TpRxIndication",
                                                              "*_ReceiveFrame", "*_OnFrame*"])
    taint_sources: list[str] = field(default_factory=lambda: ["Com_ReceiveSignal", "Com_ReceiveSignalGroup",
                                                              "Can_Read*", "CanIf_ReadRxPduData", "recv", "recvfrom",
                                                              "read", "fread", "fgets", "SoAd_*Read*", "Uart_Read*",
                                                              "Spi_ReadIB", "Lin_GetStatus", "Eth_Receive*",
                                                              "Rte_Read_*", "Rte_Receive_*"])
    # traceability (TRC rules): pattern of requirement ids in comments
    req_pattern: str = r"\b(?:REQ|SWR|SRS|SYS|SWS|SRD)[-_][A-Za-z0-9_.-]*[0-9]"
    # HIS metric limits (HIS-01)
    his_limits: dict = field(default_factory=lambda: {"STCYC": 10, "CALLING": 5, "CALLS": 7, "PARAM": 5,
                                                      "STMT": 50, "LEVEL": 4, "RETURN": 1, "GOTO": 0,
                                                      "COMF": 0.2})
    ai_model: str = "claude-opus-5-5"
    disabled_rules: list[str] = field(default_factory=list)
    extra_args: list[str] = field(default_factory=list)
    note: str = ""

    # ---- helpers -------------------------------------------------------------------------------------
    def is_isr(self, func_name: str) -> bool:
        return any(fnmatch.fnmatchcase(func_name, p) for p in self.isr_patterns)

    def is_critical_enter(self, func_name: str) -> bool:
        return any(fnmatch.fnmatchcase(func_name, p) for p in self.critical_enter)

    def is_lock_enter(self, func_name: str) -> bool:
        return self.is_critical_enter(func_name) or any(fnmatch.fnmatchcase(func_name, p) for p in self.lock_enter)

    def is_lock_exit(self, func_name: str) -> bool:
        return any(fnmatch.fnmatchcase(func_name, p) for p in self.lock_exit)

    def is_taint_entry(self, func_name: str) -> bool:
        return any(fnmatch.fnmatchcase(func_name, p) for p in self.taint_entries)

    def is_taint_source(self, func_name: str) -> bool:
        return any(fnmatch.fnmatchcase(func_name, p) for p in self.taint_sources)

    def rule_enabled(self, rule_id: str) -> bool:
        return rule_id not in self.disabled_rules

    def to_dict(self) -> dict:
        return asdict(self)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def from_dict(cls, data: dict) -> "Profile":
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    @classmethod
    def load(cls, path_or_name: str | Path) -> "Profile":
        p = Path(path_or_name)
        if not p.exists():
            p = PROFILE_DIR / f"{path_or_name}.json"
        return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))


def builtin_profiles() -> dict[str, Path]:
    """Map of profile id -> json path for the profiles shipped with ProAnaly."""
    return {p.stem: p for p in sorted(PROFILE_DIR.glob("*.json"))}
