"""Shared vocabulary of the visual-sequence skill (skills/wildlife-visual-sequence-planner)."""

RANKED_PHASES = ["setup", "approach", "attack", "pursuit", "outcome", "aftermath"]  # story order of one event
UNRANKED_PHASES = ["reaction", "establishing", "behavior", "other"]  # may appear anywhere
PHASES = RANKED_PHASES + UNRANKED_PHASES
RANK = {p: i for i, p in enumerate(RANKED_PHASES)}
DIRECTIONS = ["left_to_right", "right_to_left", "toward_camera", "away_from_camera", "static", "unclear"]
LATERAL = {"left_to_right", "right_to_left"}
ENERGY = ["low", "medium", "high"]
