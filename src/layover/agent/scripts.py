"""The scripts the fake model follows in the four demo scenarios.

Each script is the agent's side of the conversation, one booking code per script. Scenario
`suggested_messages` hold the passenger's side: the passenger speaks, the agent answers, and so on.
A script step is the n-th answer, whichever turn it falls in, so the steps of one turn end in a
`say` (or, in the refund cases, in the answer to the refund's result) and the next step starts the
next turn.

The scripts tell the story the real model tells. In the two refund cases the passenger's first
line already is the request, so the agent looks up the booking, searches the rules and asks for the
refund at once: the graph pauses for a human above the limit (the code writes the notice, not the
script) or pays on the spot below it, and the script then reads the result and answers according to
it, as a real model would. The second line asks how long the money takes, and the answer rests on
Art. 29 only.

The model proposes and the system decides. What the passenger reads is in Portuguese; every article
cited was searched earlier in the same script, and quotes `SAMPLE_RULES`.
"""

import re

from langchain_core.messages import AIMessage

from layover.agent.scripted import Step, call, say
from layover.agent.tools import (
    NO_REASON_GIVEN,
    REFUND_DENIED,
    REFUND_EXECUTED,
    REFUND_REJECTED,
)

_MONEY = re.compile(r"R\$ [\d.]+,\d{2}")
# "- VOO7001 CNF-POA, departs 2026-12-03 17:00, ON_TIME": the line `tools.py` prints for a flight.
_FLIGHT = re.compile(r"(VOO\d+) [A-Z]{3}-[A-Z]{3}, departs \d{4}-(\d{2})-(\d{2}) (\d{2}:\d{2})")

# What every scripted executed-refund line says. The kill test and the e2e specs look for this phrase.
PAID_PHRASE = "foi aprovado e enviado para pagamento"

_COULD_NOT = "Peço desculpas, não consegui concluir isso agora. Tente novamente em instantes."


def _money_in(tool_text: str) -> str:
    """The amount the system wrote in its answer, or `""`: the model never calculates one."""
    found = _MONEY.search(tool_text)
    return f" de {found.group()}" if found else ""


def _reason_in(tool_text: str) -> str:
    """The human's reason, after `REFUND_REJECTED: `, as a sentence; nothing when none was given."""
    note = tool_text.partition(": ")[2]
    return "" if note == NO_REASON_GIVEN else f" Motivo informado: {note}"


def _flights_in(tool_text: str) -> list[str]:
    """Each flight in a tool answer as `VOO7001, em 03/12 às 17:00 (horário de Brasília)`."""
    return [
        f"{number}, em {day}/{month} às {time}"
        for number, month, day, time in _FLIGHT.findall(tool_text)
    ]


def _after_refund(
    executed: str,
    rejected: str,
    denied: str | None = None,
) -> Step:
    """A step that reads the word that opens the refund result and answers for each outcome.

    `executed` may use `{amount}` (` de R$ 1.240,00`, or nothing); `rejected` may use `{reason}`.
    Any other result, and a denial when `denied` is None, gets the apology.
    """

    def react(tool_text: str) -> AIMessage:
        if tool_text.startswith(REFUND_EXECUTED):
            return say(executed.format(amount=_money_in(tool_text)))
        if tool_text.startswith(REFUND_REJECTED):
            return say(rejected.format(reason=_reason_in(tool_text)))
        if tool_text.startswith(REFUND_DENIED) and denied is not None:
            return say(denied)
        return say(_COULD_NOT)

    return react


def _offer_rebooking(tool_text: str) -> AIMessage:
    flights = _flights_in(tool_text)
    if not flights:
        return say(
            "Sinto muito: o seu voo foi cancelado e, por ora, não há voos alternativos "
            "disponíveis. Pelo Art. 21 da Resolução 400, você pode escolher o reembolso."
        )
    options = "\n".join(f"- {flight}" for flight in flights)
    first = flights[0].partition(",")[0]
    return say(
        "Sinto muito: o seu voo foi cancelado. Pelo Art. 21 da Resolução 400, a escolha é sua: "
        "reacomodação, reembolso ou execução do serviço por outra modalidade de transporte.\n"
        "A reacomodação é gratuita e pode ser feita na primeira oportunidade para o mesmo "
        "destino (Art. 28 da Resolução 400). Estes são os voos disponíveis, em horário de "
        f"Brasília:\n{options}\n"
        f"Quer que eu reacomode você no primeiro, o {first}?"
    )


def _confirm_rebooking(tool_text: str) -> AIMessage:
    flights = _flights_in(tool_text)
    if not tool_text.startswith("REBOOKED") or not flights:
        return say(_COULD_NOT)
    return say(
        f"Pronto: reacomodei você no voo {flights[0]} (horário de Brasília), sem custo, "
        "como prevê o Art. 28 da Resolução 400. Boa viagem!"
    )


# The second turn of both refund cases: "Em quanto tempo recebo o dinheiro de volta?". It rests on
# Art. 29 as `SAMPLE_RULES` quotes it (7 days from the request, observing the means of payment of
# the purchase) and says nothing else about the money: not the amount, not "integral". In delay-5h a
# human may have rejected the refund, so the answer is conditional on its approval.
_DEADLINE_QUERY = "prazo para o reembolso sete dias solicitação meios de pagamento"
_DEADLINE_ANSWER = say(
    "Quando o reembolso é aprovado, o prazo para recebê-lo é de 7 dias, a contar da data da "
    "solicitação, observados os meios de pagamento usados na compra da passagem "
    "(Art. 29 da Resolução 400)."
)


SCENARIO_SCRIPTS: dict[str, list[Step]] = {
    # LAY001: a delay over 4 hours. The first line already asks for the money back, so the refund
    # is requested at once; it is above the limit, so the graph pauses for a human, and the answer
    # after the decision comes first. The second line asks how long it takes.
    "LAY001": [
        call("get_booking", booking_code="LAY001"),
        call("search_rules", query="atraso de voo superior a quatro horas reembolso reacomodação"),
        call(
            "request_refund",
            booking_code="LAY001",
            basis="DELAY",
            justification="O voo atrasou mais de quatro horas e o passageiro pediu o reembolso.",
        ),
        _after_refund(
            executed=(
                "O seu reembolso{amount} foi aprovado e enviado para pagamento, conforme o "
                "Art. 21 da Resolução 400."
            ),
            rejected=(
                "Um atendente analisou o seu pedido e não aprovou o reembolso.{reason}\n"
                "O Art. 21 da Resolução 400 também prevê a reacomodação em outro voo."
            ),
        ),
        call("search_rules", query=_DEADLINE_QUERY),
        _DEADLINE_ANSWER,
    ],
    # LAY002: a cancelled flight. Rebooking is free and needs no human.
    "LAY002": [
        call("get_booking", booking_code="LAY002"),
        call("search_rules", query="reacomodação gratuita primeira oportunidade mesmo destino"),
        call("list_rebooking_options", booking_code="LAY002"),
        _offer_rebooking,
        call("rebook", booking_code="LAY002", flight_number="VOO7001"),
        _confirm_rebooking,
    ],
    # LAY003: a purchase made 20 hours ago for a flight 15 days away. The first line already asks
    # to cancel, so the refund is requested at once; it is below the limit, so it is paid with no
    # human. The second line asks how long the money takes.
    "LAY003": [
        call("get_booking", booking_code="LAY003"),
        call("search_rules", query="desistir da passagem prazo de 24 horas"),
        call(
            "request_refund",
            booking_code="LAY003",
            basis="WITHDRAWAL",
            justification="O passageiro desistiu da compra feita há cerca de 20 horas.",
        ),
        _after_refund(
            executed=(
                "Pronto: o seu reembolso{amount} foi aprovado e enviado para pagamento. Pelo "
                "Art. 11 da Resolução 400, "
                "você pode desistir da passagem, sem ônus, em até 24 horas depois de receber o "
                "comprovante, nas compras feitas com 7 dias ou mais de antecedência do embarque."
            ),
            rejected="O pedido de reembolso não foi aprovado.{reason}",
        ),
        call("search_rules", query=_DEADLINE_QUERY),
        _DEADLINE_ANSWER,
    ],
    # LAY004: a 40-minute delay. The system denies the refund; the right at hand is information.
    "LAY004": [
        call("get_booking", booking_code="LAY004"),
        call("search_rules", query="atraso de voo superior a quatro horas reembolso"),
        call(
            "request_refund",
            booking_code="LAY004",
            basis="DELAY",
            justification="O passageiro pede reembolso por um atraso de 40 minutos.",
        ),
        _after_refund(
            executed=(
                "O reembolso{amount} foi aprovado e enviado para pagamento. O valor chega em "
                "até 7 dias, a contar do pedido (Art. 29 da Resolução 400)."
            ),
            rejected="O pedido de reembolso não foi aprovado.{reason}",
            denied=(
                "Não posso fazer esse reembolso. O Art. 21 da Resolução 400 dá ao passageiro "
                "a escolha pelo reembolso quando o atraso passa de quatro horas, e o atraso do "
                "seu voo é de 40 minutos."
            ),
        ),
        call("search_rules", query="informar passageiro atraso previsão de partida"),
        say(
            "Neste atraso de 40 minutos, o que a Resolução 400 garante é o direito à "
            "informação: pelo Art. 20, a companhia deve informar o passageiro de forma clara "
            "e assim que souber do atraso, mantendo a informação atualizada, com a previsão de "
            "partida do voo quando já conhecida. Se você pedir, o motivo do atraso deve ser "
            "dado por escrito (Art. 20, § 2º)."
        ),
    ],
}
