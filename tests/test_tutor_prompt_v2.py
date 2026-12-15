"""Alias do arquivo de aceitacao do todo 10.

O BRIEFING do todo 10 nomeia o arquivo `tests/test_tutor_prompt_v2.py`;
a tarefa que despachou este executor nomeia `tests/test_prompt_goal.py`.
Os DOIS nomes existem para que qualquer um dos dois comandos de aceite
funcione, sem duplicar a definicao dos testes: este arquivo reexporta os
`test_*` E os fixtures do modulo de implementacao.

`import *` e o mecanismo correto aqui: o pytest registra um fixture pelo
nome presente no namespace do modulo de teste, e a copia do `import *`
leva tanto os testes quanto os fixtures (`client`, `db_file`,
`mock_llm`) para este namespace.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.test_prompt_goal import *  # noqa: F401,F403
