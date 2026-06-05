import contextvars
import uuid
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional

# Setup logger context
logger = logging.getLogger("app.services.trace_service")

# Task-local storage to track the active trace execution context
active_trace_context: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    "active_trace_context", default=None
)

class TraceService:
    def start_trace(self, trip_request_id: uuid.UUID, trace_id: Optional[uuid.UUID] = None) -> contextvars.Token:
        """Initialize a new execution trace context and store it in task-local variable."""
        t_id = trace_id or uuid.uuid4()
        trace_data = {
            "trace_id": str(t_id),
            "trip_request_id": str(trip_request_id),
            "timestamp": datetime.utcnow().isoformat(),
            "fallback_used": False,
            "steps": [],
            "component_logs": []
        }
        return active_trace_context.set(trace_data)

    def end_trace(self, token: contextvars.Token) -> None:
        """Reset the active trace context contextvar to its previous state."""
        active_trace_context.reset(token)

    def get_current_trace(self) -> Optional[Dict[str, Any]]:
        """Retrieve the active trace dict from task-local context."""
        return active_trace_context.get()

    def add_step(
        self, 
        node_name: str, 
        status: str, 
        duration_seconds: float, 
        **metadata
    ) -> None:
        """Record high-level LangGraph node execution details."""
        trace = self.get_current_trace()
        if trace is not None:
            step_info = {
                "node": node_name,
                "status": status,
                "duration_seconds": duration_seconds,
                "timestamp": datetime.utcnow().isoformat(),
                **metadata
            }
            trace["steps"].append(step_info)

    def log_component(self, component_name: str, message: str, **metadata) -> None:
        """Allow individual components to self-report their operations and metrics."""
        trace = self.get_current_trace()
        if trace is not None:
            log_entry = {
                "component": component_name,
                "message": message,
                "timestamp": datetime.utcnow().isoformat(),
                **metadata
            }
            trace["component_logs"].append(log_entry)

    def set_fallback_used(self, fallback_used: bool) -> None:
        """Set fallback flag in the active trace."""
        trace = self.get_current_trace()
        if trace is not None:
            trace["fallback_used"] = fallback_used

    def save_trace(self) -> None:
        """Persist the active trace context into local traces.json file."""
        trace = self.get_current_trace()
        if not trace:
            return

        trace_path = Path(__file__).parent.parent / "db" / "traces.json"
        try:
            trace_path.parent.mkdir(parents=True, exist_ok=True)
            if trace_path.exists():
                with open(trace_path, "r", encoding="utf-8") as f:
                    traces = json.load(f)
            else:
                traces = []
                
            traces.append(trace)
            
            # Keep the trace file size bounded to the last 100 entries
            with open(trace_path, "w", encoding="utf-8") as f:
                json.dump(traces[-100:], f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Failed to save trace to traces.json: {e}")

trace_service = TraceService()
