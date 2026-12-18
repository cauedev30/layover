"""A fixed handful of Resolution 400 passages and a keyword retriever over them.

It serves the tests and the terminal demo; the real search arrives with the vector store.
`SAMPLE_RULES` quotes arts. 11, 20, 21, 27, 28 and 29 verbatim from `data/anac/resolucao-400.md`
(a test checks every paragraph against that file).
"""

import re

from layover.rag.types import RuleChunk

SOURCE = "Resolução ANAC 400"

_WORD = re.compile(r"[^\W\d_]{4,}")


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


class StaticRetriever:
    """Ranks chunks by how many distinct query words (4+ letters) appear in them."""

    def __init__(self, chunks: list[RuleChunk]) -> None:
        self._chunks = list(chunks)
        self._words = [_words(f"{chunk.heading} {chunk.text}") for chunk in self._chunks]

    def search(self, query: str, k: int = 4) -> list[RuleChunk]:
        query_words = _words(query)
        scored = [
            (len(query_words & chunk_words), position)
            for position, chunk_words in enumerate(self._words)
        ]
        ranked = sorted(
            (item for item in scored if item[0] > 0), key=lambda item: (-item[0], item[1])
        )
        return [
            self._chunks[position].model_copy(update={"score": float(score)})
            for score, position in ranked[:k]
        ]

    def by_article(self, article: str) -> RuleChunk | None:
        chunk = next((chunk for chunk in self._chunks if chunk.article == article), None)
        return None if chunk is None else chunk.model_copy(update={"score": 1.0})


def _rule(article: str, paragraphs: list[str]) -> RuleChunk:
    return RuleChunk(
        source=SOURCE,
        article=article,
        heading=f"Art. {article}",
        text="\n\n".join(paragraphs),
        score=0.0,
    )


SAMPLE_RULES: list[RuleChunk] = [
    _rule(
        "11",
        [
            (
                "Art. 11. O usuário poderá desistir da passagem aérea adquirida, sem qualquer "
                "ônus, desde que o faça no prazo de até 24 (vinte e quatro) horas, a contar do "
                "recebimento do seu comprovante."
            ),
            (
                "Parágrafo único. A regra descrita no caput deste artigo somente se aplica às "
                "compras feitas com antecedência igual ou superior a 7 (sete) dias em relação à "
                "data de embarque."
            ),
        ],
    ),
    _rule(
        "20",
        [
            (
                "Art. 20. O transportador deverá informar ao passageiro, de forma clara, "
                "acessível e tão logo tenha conhecimento da ocorrência, inclusive por meio de "
                "canais digitais, sobre atraso, cancelamento de voo, interrupção do serviço ou "
                "preterição de embarque, mantendo as informações atualizadas enquanto perdurar "
                "a ocorrência. (Redação dada pela Resolução nº 813, de 23.09.2026)"
            ),
            (
                "§ 1º As informações de que trata o caput deverão abranger, no mínimo: (Redação "
                "dada pela Resolução nº 813, de 23.09.2026)"
            ),
            (
                "I - a situação da ocorrência e a previsão atualizada de partida do voo, quando "
                "conhecida; (Incluído pela Resolução nº 813, de 23.09.2026)"
            ),
            (
                "II - as alternativas disponíveis para reacomodação, bem como, quando cabíveis, "
                "as opções de reembolso ou de execução do serviço por outra modalidade de "
                "transporte; e (Incluído pela Resolução nº 813, de 23.09.2026)"
            ),
            (
                "III - os procedimentos para obtenção da assistência material prevista nesta "
                "Resolução. (Incluído pela Resolução nº 813, de 23.09.2026)"
            ),
            (
                "§ 2º A informação sobre o motivo do atraso, do cancelamento, da interrupção do "
                "serviço e da preterição deverá ser prestada por escrito pelo transportador, "
                "sempre que solicitada pelo passageiro."
            ),
            (
                "§ 3º As informações disponibilizadas por meio de canais digitais deverão "
                "indicar a data e o horário da última atualização. (Incluído pela Resolução nº "
                "813, de 23.09.2026)"
            ),
        ],
    ),
    _rule(
        "21",
        [
            (
                "Art. 21. O transportador deverá oferecer as alternativas de reacomodação, "
                "reembolso e execução do serviço por outra modalidade de transporte, devendo a "
                "escolha ser do passageiro, nos seguintes casos:"
            ),
            (
                "I - atraso de voo por mais de quatro horas em relação ao horário originalmente "
                "contratado;"
            ),
            "II - cancelamento de voo ou interrupção do serviço;",
            "III - preterição de passageiro; e",
            (
                "IV - perda de voo subsequente pelo passageiro, nos voos com conexão, inclusive "
                "nos casos de troca de aeroportos, quando a causa da perda for do "
                "transportador."
            ),
            (
                "Parágrafo único. As alternativas previstas no caput deste artigo deverão ser "
                "imediatamente oferecidas aos passageiros quando o transportador dispuser "
                "antecipadamente da informação de que o voo atrasará mais de 4 (quatro) horas "
                "em relação ao horário originalmente contratado."
            ),
        ],
    ),
    _rule(
        "27",
        [
            (
                "Art. 27. O transportador deverá assegurar ao passageiro, no território "
                "nacional, a prestação das seguintes assistências materiais: (Redação dada pela "
                "Resolução nº 813, de 23.09.2026)"
            ),
            (
                "II - alimentação adequada, por meio de crédito para alimentação, refeição ou "
                "solução equivalente, nos casos de espera superior a 2 (duas) horas; e (Redação "
                "dada pela Resolução nº 813, de 23.09.2026)"
            ),
            (
                "III - hospedagem, quando houver necessidade de pernoite, além do transporte de "
                "ida e volta entre o aeroporto e o local de hospedagem, nos casos de espera "
                "superior a 4 (quatro) horas. (Redação dada pela Resolução nº 813, de "
                "23.09.2026)"
            ),
            (
                "§ 1º O transportador poderá deixar de oferecer hospedagem ao passageiro "
                "residente na localidade do aeroporto de origem, devendo assegurar, "
                "gratuitamente, o transporte de ida e volta entre o aeroporto e a residência do "
                "passageiro. (Redação dada pela Resolução nº 813, de 23.09.2026)"
            ),
            (
                "§ 2º No caso de passageiro com deficiência ou com mobilidade reduzida e de "
                "seus acompanhantes, a assistência prevista no inciso III do caput deverá ser "
                "fornecida independentemente da exigência de pernoite, salvo quando puder ser "
                "substituída por acomodação adequada às suas necessidades e houver concordância "
                "expressa do passageiro ou acompanhante. (Redação dada pela Resolução nº 813, "
                "de 23.09.2026)"
            ),
            (
                "§ 3º O transportador poderá deixar de oferecer assistência material quando o "
                "passageiro optar pela reacomodação em voo próprio do transportador a ser "
                "realizado em data e horário de conveniência do passageiro ou pelo reembolso "
                "integral da passagem aérea."
            ),
        ],
    ),
    _rule(
        "28",
        [
            (
                "Art. 28. A reacomodação será gratuita, não se sobreporá aos contratos de "
                "transporte já firmados e terá precedência em relação à celebração de novos "
                "contratos de transporte, devendo ser feita, à escolha do passageiro, nos "
                "seguintes termos:"
            ),
            (
                "I - em voo próprio ou de terceiro para o mesmo destino, na primeira "
                "oportunidade; ou"
            ),
            (
                "II - em voo próprio do transportador a ser realizado em data e horário de "
                "conveniência do passageiro."
            ),
            (
                "Parágrafo único. Os PNAEs, nos termos da Resolução nº 280, de 2013, terão "
                "prioridade na reacomodação."
            ),
        ],
    ),
    _rule(
        "29",
        [
            (
                "Art. 29. O prazo para o reembolso será de 7 (sete) dias, a contar da data da "
                "solicitação feita pelo passageiro, devendo ser observados os meios de "
                "pagamento utilizados na compra da passagem aérea."
            ),
            (
                "Parágrafo único. Nos casos de reembolso, os valores previstos no art. 4º, § "
                "1º, incisos II e III, desta Resolução, deverão ser integralmente restituídos."
            ),
        ],
    ),
]
