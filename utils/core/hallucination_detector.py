from utils.infrastructure.monitoring.telemetry_paths import telemetry_path
import re
import json
from typing import Optional
import threading

from utils.core import private_turn

_hallucination_log_lock = threading.Lock()
from utils.infrastructure.logging.kaia_logger import log_warning
from utils.infrastructure.logging.swallowed import swallowed

class HallucinationDetector:
    """Detect and prevent hallucination feedback loops"""
    
    HALLUCINATION_PATTERNS = [
        # Structural leaks
        r"<recorded_knowledge",
        r"</recorded_knowledge>",
        r"\[INTERNAL REFLECTION",
        r"\[CONVERSATION HISTORY",
        r"\[IDENTITY CORE",
        r"\b(the\s+)?(rag (nodes?|results?)|retrieval (archives?|nodes?))\b",
        r"\btunable (parameters?|filters?)\b",
        r"\baid\s*\d+\b",
        # Unless it carries a percentage: a measured reading (kaia_telemetry)
        # is allowed; "my context window is optimized" is not.
        r"\b(my|the model's|the ai's)\s+context (window|limits?|optimized?)\b(?![^.\n]{0,60}\d+\s?%)",
        r"\bmy retrieval (system|archives?|nodes?)\b",
        


        # Admitted Fabrications
        r"\b(my memory is faulty|was a fabrication|mimicking a conversational style|placeholder for a topic)\b",
        r"\b(sorry for the confusion|extrapolating from my general observations|no actual thread with that title)\b",
        r"\bwas\s+recalling\s+the\s+wrong\s+study\b"
    ]
    
    _compiled_pattern = re.compile("|".join(HALLUCINATION_PATTERNS), re.IGNORECASE)

    @classmethod
    def contains_hallucination(cls, text: str) -> bool:
        """Check if text contains known hallucination patterns"""
        return bool(cls._compiled_pattern.search(text))

    @staticmethod
    def log_detection(query: str, response_snippet: str, pattern_matched: str, 
                      confidence: float, action_taken: str):
        """Append a detection event to the rotating hallucination log.
        
        Args:
            query: The user's query that triggered generation.
            response_snippet: First 200 chars of the response that was flagged.
            pattern_matched: The specific pattern or keyword that triggered detection.
            confidence: 0.0–1.0 score. 1.0 = certain hallucination. 0.5 = heuristic catch.
            action_taken: 'cleaned', 'suppressed', 'warned', or 'passed'.
        """
        import os
        # Routed through telemetry_path so a test run cannot pollute the figure
        # !sysmon reports — without it the file fills with unit-test fixtures.
        log_path = telemetry_path("memory/hallucination_log.jsonl")
        entry = {
            "timestamp": __import__('time').time(),
            "date": __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            "query_snippet": private_turn.text(query[:100]),
            "response_snippet": private_turn.text(response_snippet[:200]),
            "pattern_matched": pattern_matched,
            "confidence": round(confidence, 3),
            "action_taken": action_taken
        }
        try:
            os.makedirs("memory", exist_ok=True)
            with _hallucination_log_lock:
                with open(log_path, 'a', encoding='utf-8') as f:
                    f.write(json.dumps(entry) + '\n')
                # Rotate: keep last 500 entries only (atomic)
                with open(log_path, 'r', encoding='utf-8') as f:
                    lines = f.readlines()
                if len(lines) > 500:
                    from utils.core.atomic_write import write_atomic
                    write_atomic(log_path, "".join(lines[-500:]))
            log_warning(
                f"⚠️ Hallucination Detector: pattern '{pattern_matched}' detected. "
                f"Action taken: {action_taken}."
            )
        except Exception as _lost:
            swallowed(_lost)  # Never let logging break the main flow

    @classmethod
    def clean_response(cls, response: str, query: str = "") -> Optional[str]:
        """Remove hallucinated content from response"""
        if not cls.contains_hallucination(response):
            return response
        
        # Identify what pattern matched for logging
        match = cls._compiled_pattern.search(response)
        matched_pattern = match.group(0) if match else "unknown"
        
        # Split into lines and filter out hallucinated ones
        lines = response.split('\n')
        clean_lines = []
        
        for line in lines:
            if not cls.contains_hallucination(line):
                clean_lines.append(line)
            # else: Skip contaminated lines to avoid visible artifacts like "..." in the response
        
        # If we removed too much, signal failure by returning None
        clean_response = '\n'.join(clean_lines).strip()
        
        action = "cleaned" if clean_response else "suppressed"
        cls.log_detection(
            query=query if isinstance(query, str) else "",
            response_snippet=response[:200] if response else "",
            pattern_matched=matched_pattern,
            confidence=0.9,
            action_taken=action
        )
        
        if not clean_response:
            return None
        
        return clean_response
