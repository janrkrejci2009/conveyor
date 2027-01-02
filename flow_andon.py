"""Classify blocked cards from their wait episodes without IO or a clock."""

from collections.abc import Collection, Iterable, Mapping


def _exclusion(
    episode: Mapping, assignee: str | None, responsibles: Collection[str],
) -> tuple[str, str] | None:
    state = episode.get("estado")
    if state == "indeterminado":
        return "desconhecido", "historico_indeterminado"
    if state != "aberto" or episode.get("liberado_event_id") is not None:
        return "nao_acionavel", "sem_espera_aberta"
    if episode.get("tipo") != "gave_up":
        return "nao_acionavel", "espera_nao_tecnica"
    if episode.get("sticky"):
        return "nao_acionavel", "retido_para_operador"
    if episode.get("kind") or episode.get("kind_reescrito"):
        return "nao_acionavel", "classificado"
    if assignee is None or not assignee.strip():
        return "desconhecido", "sem_responsavel"
    if assignee not in responsibles:
        return "nao_acionavel", "fora_da_lista"
    return None


def _age_seconds(episode: Mapping) -> int | None:
    age = episode.get("idade_s")
    if age is None:
        return None
    try:
        return int(age)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("invalid episode age") from None


def _band(age: int) -> str:
    if age < 1800:
        return "inicial"
    if age < 7200:
        return "30m"
    if age < 21600:
        return "2h"
    return "6h"


def _row_order(row: Mapping) -> tuple:
    event_id = row["inicio_event_id"]
    return row["board"], row["task_id"], event_id is None, event_id


def classify(
    tasks: Iterable[Mapping], episodes: Iterable[Mapping], responsibles: Collection[str],
) -> dict:
    """Put each blocked card in one bucket, using the last episode in input order."""
    latest = {(episode["board"], episode["task_id"]): episode for episode in episodes}
    result = {"incidentes": [], "nao_acionavel": [], "desconhecido": []}
    for task in tasks:
        if task.get("status") != "blocked":
            continue
        board, task_id = task["board"], task["task_id"]
        episode = latest.get((board, task_id), {})
        assignee = task.get("assignee")
        exclusion = _exclusion(episode, assignee, responsibles)
        age = _age_seconds(episode)
        row = {
            "board": board,
            "task_id": task_id,
            "inicio_event_id": episode.get("inicio_event_id"),
            "idade_s": age,
        }
        if exclusion is not None:
            bucket, reason = exclusion
            result[bucket].append({**row, "motivo": reason})
        elif age is None:
            result["desconhecido"].append({**row, "motivo": "idade_invalida"})
        else:
            result["incidentes"].append({
                **row, "responsavel": assignee, "evidencia": "gave_up", "faixa": _band(age),
            })

    for rows in result.values():
        rows.sort(key=_row_order)
    return result


def project(result: Mapping) -> dict:
    """Keep only incident fields that do not change within an age band."""
    return {
        "incidentes": [
            {key: value for key, value in row.items() if key != "idade_s"}
            for row in result["incidentes"]
        ],
    }
