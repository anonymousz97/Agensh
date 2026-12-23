"""Factory controls assignment and delivery. Team skills may request a budget pause."""

from skills.infra.config import SkillConfig
from skills.library.token_budget import register_token_budget
from tasks.software_factory.assignment import ROLE

config = SkillConfig('software-factory')
config.setup(
    hours='2h', workers=1, board_id='team', channel='team-task',
    network='offline', model_route=False, max_model_tokens=0,
)
config.prompt('agents', ROLE)
# No self-selection hooks or wake messages. A DM cannot open a Factory turn.
register_token_budget(config, stop='pause')
