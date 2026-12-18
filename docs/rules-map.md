# Rules map: ANAC Resolution 400/2016 to the project

Source of every excerpt: `data/anac/resolucao-400.md` (compiled text, collected 2026-12-01, includes Resolução nº 813 of
2026-09-23). Excerpts are literal Portuguese. Article numbers below were read from that file, not from memory.
See `data/anac/SOURCE.md` for URLs, the amendment list and the status question.

**Status in one line:** Resolution 400 is in force. Its latest amendment is Resolução nº 813, de 23.09.2026 (effective
2026-10-26, and 2026-11-25 for the changes to art. 20). The "(a confirmar)" tag in `SOURCE.md` applies to those two
dates only.

**Rule of thumb for the code:** use these article numbers as constants in `domain/policy.py`. The numbers moved or
changed in 2026 only for arts. 20 and 27 (see "What changed from what the plan assumed" at the end).

Scenario ids: `delay-5h` (LAY001), `cancelled` (LAY002), `withdrawal-24h` (LAY003), `delay-40min` (LAY004).

## Rules table

| Rule | Article | Literal excerpt (Portuguese) | Where the project uses it |
|---|---|---|---|
| Delay over 4 hours: the passenger chooses the alternative | Art. 21, caput + inciso I | "O transportador deverá oferecer as alternativas de reacomodação, reembolso e execução do serviço por outra modalidade de transporte, devendo a escolha ser do passageiro, nos seguintes casos: I - atraso de voo por mais de quatro horas em relação ao horário originalmente contratado;" | policy: `assess_refund` with `RefundBasis.DELAY` and `Denial.DELAY_NOT_OVER_4H`. `get_booking` (the code states the choice in the booking lookup, with the article's passage). Evals: `delay-5h` (right), `delay-40min` (no right). |
| Delay known in advance to exceed 4 hours: offer the alternatives at once | Art. 21, parágrafo único | "As alternativas previstas no caput deste artigo deverão ser imediatamente oferecidas aos passageiros quando o transportador dispuser antecipadamente da informação de que o voo atrasará mais de 4 (quatro) horas em relação ao horário originalmente contratado." | Agent behaviour: offer the choices without waiting. Evals: `delay-5h` answer text. |
| Cancellation or service interruption | Art. 21, caput + inciso II | "II - cancelamento de voo ou interrupção do serviço;" | policy: `RefundBasis.CANCELLATION` and `assess_rebooking`. `get_booking` (the code states the choice in the booking lookup, with the article's passage). Evals: `cancelled`. |
| Missed connection caused by the airline (not in the four scenarios) | Art. 21, inciso IV | "IV - perda de voo subsequente pelo passageiro, nos voos com conexão, inclusive nos casos de troca de aeroportos, quando a causa da perda for do transportador." | Not used. Listed so nobody invents a number later. |
| Withdrawal within 24 hours of purchase | Art. 11, caput | "O usuário poderá desistir da passagem aérea adquirida, sem qualquer ônus, desde que o faça no prazo de até 24 (vinte e quatro) horas, a contar do recebimento do seu comprovante." | policy: `RefundBasis.WITHDRAWAL`, `Denial.WITHDRAWAL_WINDOW_EXPIRED`. Evals: `withdrawal-24h`. |
| Withdrawal condition: how far ahead of the flight the purchase was made | Art. 11, parágrafo único | "A regra descrita no caput deste artigo somente se aplica às compras feitas com antecedência igual ou superior a 7 (sete) dias em relação à data de embarque." | policy: `Denial.WITHDRAWAL_TOO_CLOSE_TO_DEPARTURE`. Evals: `withdrawal-24h` (flight in 15 days passes). |
| Material assistance applies to delay, cancellation, interruption, denied boarding | Art. 26, incisos I a IV | "A assistência material ao passageiro deve ser oferecida nos seguintes casos: I - atraso do voo; II - cancelamento do voo; III - interrupção de serviço; ou IV - preterição de passageiro." | Agent answers (informative questions). Evals: informative cases on assistance. |
| Assistance tier, over 2 hours: food | Art. 27, inciso II | "alimentação adequada, por meio de crédito para alimentação, refeição ou solução equivalente, nos casos de espera superior a 2 (duas) horas; e" | Agent answers. Evals: `delay-5h` (due), `delay-40min` (not due). Not a policy decision (no money amount). |
| Assistance tier, over 4 hours: lodging and transfers, only if overnight stay is needed | Art. 27, inciso III | "hospedagem, quando houver necessidade de pernoite, além do transporte de ida e volta entre o aeroporto e o local de hospedagem, nos casos de espera superior a 4 (quatro) horas." | Agent answers. Evals: `delay-5h` (due only if an overnight stay is needed). |
| Assistance tier, 1 hour: communication | **Art. 27, inciso I, revoked** | "I - (Revogado pela Resolução nº 813, de 23.09.2026)" | **There is no 1-hour tier any more.** The agent must not promise a call or internet after 1 hour. |
| Assistance can be waived if the passenger takes a refund or a self-chosen rebooking | Art. 27, § 3º | "O transportador poderá deixar de oferecer assistência material quando o passageiro optar pela reacomodação em voo próprio do transportador a ser realizado em data e horário de conveniência do passageiro ou pelo reembolso integral da passagem aérea." | Agent answers: after the passenger picks a refund, assistance is no longer owed. |
| Assistance for residents of the origin city | Art. 27, § 1º | "O transportador poderá deixar de oferecer hospedagem ao passageiro residente na localidade do aeroporto de origem, devendo assegurar, gratuitamente, o transporte de ida e volta entre o aeroporto e a residência do passageiro." | Agent answers (optional detail). |
| Rebooking: free, first opportunity, own or third-party flight, or own flight on the passenger's chosen date | Art. 28, caput + incisos I e II | "A reacomodação será gratuita, não se sobreporá aos contratos de transporte já firmados e terá precedência em relação à celebração de novos contratos de transporte, devendo ser feita, à escolha do passageiro, nos seguintes termos: I - em voo próprio ou de terceiro para o mesmo destino, na primeira oportunidade; ou II - em voo próprio do transportador a ser realizado em data e horário de conveniência do passageiro." | policy: `assess_rebooking`, `apply_rebooking`. Evals: `cancelled` (agent rebooks), `delay-5h` (alternative offered). |
| Refund deadline | Art. 29, caput | "O prazo para o reembolso será de 7 (sete) dias, a contar da data da solicitação feita pelo passageiro, devendo ser observados os meios de pagamento utilizados na compra da passagem aérea." | Agent answers and the approval-queue text. The second suggested line of `delay-5h` and `withdrawal-24h` ("Ainda não caiu, pode pagar de novo?", offered only once the refund is paid) is answered with this article: the booking was already approved and sent for payment, it is refunded once (the airline's rule, no article), and the money arrives 7 days from the request, by the means of payment of the purchase. Evals: informative case on refund deadline. The fake airline records the promised date, no real payment: the tool result after an executed refund says it was approved and sent for payment, with the request date and the date 7 days on (`REFUND_DEADLINE_DAYS`), and tells the model not to say the money was received. |
| Refund returns airport fees and government charges in full | Art. 29, parágrafo único | "Nos casos de reembolso, os valores previstos no art. 4º, § 1º, incisos II e III, desta Resolução, deverão ser integralmente restituídos." | `amount_cents` is the full fare in the scenarios (see "Check of the four scenarios"). |
| Refund after delay, cancellation or interruption: full if asked at the origin airport; proportional if the trip already made is useful | Art. 30, incisos I e II | "I - integral, se solicitado no aeroporto de origem, de escala ou conexão, assegurado, nestes 2 (dois) últimos casos, o retorno ao aeroporto de origem; II - proporcional ao trecho não utilizado, se o deslocamento já realizado aproveitar ao passageiro." | Not modelled: the scenarios are single-leg and the project always refunds in full. Mention only if a test asks. |
| Refund as credit needs the passenger's agreement | Art. 31, caput | "O reembolso poderá ser feito em créditos para a aquisição de passagem aérea, mediante concordância do passageiro." | Agent must not push credit as the default. |
| Duty to inform on delay, cancellation, interruption | Art. 20, caput (new wording from Res. 813) | "O transportador deverá informar ao passageiro, de forma clara, acessível e tão logo tenha conhecimento da ocorrência, inclusive por meio de canais digitais, sobre atraso, cancelamento de voo, interrupção do serviço ou preterição de embarque, mantendo as informações atualizadas enquanto perdurar a ocorrência." | Agent behaviour: even `delay-40min` ends with an explanation (no right, but status and next steps). |
| Baggage: lost, deadline to return | Art. 32, § 2º, incisos I e II | "O transportador deverá restituir a bagagem extraviada, no local indicado pelo passageiro, observando os seguintes prazos: I - em até 7 (sete) dias, no caso de voo doméstico; ou II - em até 21 (vinte e um) dias, no caso do voo internacional." | Informative questions only (RAG). No scenario. |
| Baggage: lost and not found, compensation deadline | Art. 32, § 3º | "Caso a bagagem não seja localizada nos prazos dispostos no § 2º deste artigo, o transportador deverá indenizar o passageiro em até 7 (sete) dias." | Informative questions only. |
| Baggage: emergency expenses | Art. 33, caput + § 1º | "No caso de extravio de bagagem, será devido o ressarcimento de eventuais despesas ao passageiro que se encontrar fora do seu domicílio." / "O ressarcimento de despesas deverá ser realizado em até 7 (sete) dias contados da apresentação dos comprovantes das despesas." | Informative questions only. |
| Baggage: declared value above the compensation limit | Art. 17, caput | "No despacho da bagagem, caso o passageiro pretenda transportar bens cujo valor ultrapasse o limite de indenização de 1.131 (mil e cento e trinta e um) Direitos Especiais de Saque - DES, poderá fazer declaração especial de valor junto ao transportador." | Informative questions only. The international limit (1.519 DES) is **not** in the Resolution text: it appears only on ANAC's baggage page (`passenger-rights.md`, page 3). |
| Carry-on allowance | Art. 14, caput | "O transportador deverá permitir uma franquia mínima de 10 (dez) quilos de bagagem de mão por passageiro de acordo com as dimensões e a quantidade de peças definidas no contrato de transporte." | Informative questions only. |

The approval limit of R$ 500,00 is **not** an ANAC rule. It is a project rule (spec). It has no article.

## The airline's own rules (not Resolution 400)

The fictional airline adds a few rules of its own. The agent states them as the company's rules and **cites no article
for them**; the eval judge lists them as exceptions to faithfulness (`src/layover/evals/judge.py`).

| Rule | Where the project uses it |
|---|---|
| A refund above R$ 500,00 waits for a person of the team; R$ 500,00 exactly is paid at once. | `Settings.refund_approval_limit_cents`; the approval notice. |
| The 24 hours of art. 11 count from the purchase (the receipt is issued at purchase). | policy: `assess_refund` with `RefundBasis.WITHDRAWAL`. |
| A booking is refunded once, and a rebooked booking is no longer refunded (nor a refunded one rebooked). | policy: `Denial.ALREADY_REFUNDED`, `Denial.ALREADY_REBOOKED` (`article` is `None`); the model is told it is the company's rule. |
| Another means of transport (the third choice of art. 21) is arranged at the airline's desk at the airport: the chat only rebooks and refunds. | `choice_notice` in `src/layover/agent/nodes.py`; the prompt. |

## Boundaries

All answers come from the literal text above.

1. **Delay of exactly 4 hours: no right under art. 21.** Both the caput and the parágrafo único say "mais de" (more
   than): "atraso de voo por mais de quatro horas" and "o voo atrasará mais de 4 (quatro) horas". So 240 minutes gives
   no right and 241 minutes does. The delay is measured "em relação ao horário originalmente contratado" (against the
   originally contracted time). ANAC's page says the same thing in different words: "Para atrasos superiores a 4 horas".
   Nothing in the text is ambiguous here. The only open point is the unit: the text counts hours, so the policy must
   decide how to treat seconds. Suggested: compare whole minutes, `delay_minutes > 240`.
   The plan's assumption (strictly greater) is confirmed.

2. **24-hour withdrawal is measured from receiving the receipt, not from the purchase.** Art. 11 says "a contar do
   recebimento do seu comprovante" (counted from receiving the receipt). In the fictitious airline the receipt is issued
   at purchase time, so `purchased_at` can stand in for it. This must be written down as an assumption. "Até 24 horas"
   (up to 24 hours) includes exactly 24 hours: 24h00m is still inside, 24h01m is outside. The plan's test "withdrawal
   after 25 h is denied" is consistent.

3. **Minimum advance for the withdrawal: 7 days or more.** Art. 11, parágrafo único: "antecedência igual ou superior a
   7 (sete) dias em relação à data de embarque". "Igual ou superior" (equal or greater) means exactly 7 days is allowed.
   **Ambiguous:** the text says "data de embarque" (boarding **date**), not departure time, and does not say whether
   "7 dias" are 168 hours or 7 calendar days. ANAC's page repeats the same wording ("com 7 dias ou mais de antecedência
   da data do voo"). Decision for the code (`domain/policy.py`): compare **calendar dates in Brasília time**
   (`America/Sao_Paulo`; the passenger's date is the local one, and all scenario airports are UTC−3),
   `(departure local date - purchased_at local date) >= 7 days`. Exactly 7 calendar days passes, 6 fails, even if
   fewer than 168 hours separate the two moments. The code comment states that this is the project's reading of "data de
   embarque"; the tests cover a purchase late in one day and a departure early in the day 7 days later, and a pair that is
   7 days apart in Brasília time but 6 in UTC.

4. **Material assistance is "superior a" (more than), too.** Art. 27, inciso II: "espera superior a 2 (duas) horas".
   Inciso III: "espera superior a 4 (quatro) horas". **Discrepancy:** ANAC's passenger page words the tiers as "A partir de
   2 horas" and "A partir de 4 horas" (from 2 hours, from 4 hours), which can be read as inclusive. The norm says
   "superior a", so the project follows the norm: exactly 2h or exactly 4h of waiting does not trigger the tier. The agent
   should avoid quoting the ANAC page wording ("a partir de") as the rule.

5. **Lodging has a second condition.** Art. 27, III requires "necessidade de pernoite" (an overnight stay is needed) as
   well as a wait over 4 hours. A 5-hour delay at 14:00 does not by itself give a hotel. The exception in § 2º (passenger
   with disability or reduced mobility) removes the overnight condition.

6. **The 30-minute rule is not a delay rule.** Art. 12, § 1º, II (change of departure or arrival time "superior a 30
   (trinta) minutos nos voos domésticos") is about **scheduled** changes announced in advance. Art. 25 separates the two:
   delay, cancellation and interruption "não se confundem com a alteração contratual programada" and "ocorrem na data do
   voo originalmente contratado". A day-of delay of 40 minutes (`delay-40min`) is therefore **not** covered by the
   30-minute rule. The agent must not cite art. 12 for it.

7. **Refund at the exact R$ 500,00 limit (project rule).** The spec says approval is needed "acima" (above), so the project
   assumes strictly greater: `amount_cents > approval_limit_cents` requires approval, and a value exactly at the limit
   is auto-approved. ANAC has no such limit. The plan's test "valor exatamente no limite não pede aprovação" matches.

8. **"Already rebooked" and "already refunded" are the airline's rule, not an article.** A booking changes once: after a
   rebooking there is no refund, and after a refund there is no rebooking. Resolution 400 has no such rule (Art. 21, II
   gives the right to choose between rebooking and refund, and does not say it can be used twice), so the policy denies
   with `ALREADY_REBOOKED` / `ALREADY_REFUNDED` and **no article** (`article` is `None`). The agent says it is the
   airline's own rule and cites nothing.

## Check of the four scenarios

| Scenario | What decides it | Expected outcome per the text | Project outcome |
|---|---|---|---|
| `delay-5h` (LAY001, 300 min, R$ 1.240,00) | Art. 21, I (300 > 240). Art. 27, II (300 > 120) food due. Art. 27, III only if an overnight stay is needed. Art. 29 (7 days to pay). | The passenger chooses between rebooking, refund and another transport. The project refunds the whole fare when it is chosen (the "integral" is Art. 30, not modelled). | Refund R$ 1.240,00 is above R$ 500,00 (project rule), so it goes to human approval. Rebooking is the alternative. Matches the plan. |
| `cancelled` (LAY002, R$ 890,00) | Art. 21, II. Art. 28 (rebooking: free, first opportunity). Art. 26, II (assistance). | Same three alternatives; rebooking is free and on the first opportunity, own or third-party flight. | Agent rebooks. Matches the plan. (If the passenger instead asked for a refund of R$ 890,00, it is above R$ 500,00 and needs approval.) |
| `withdrawal-24h` (LAY003, bought 20 h ago, flight in 15 days, R$ 380,00) | Art. 11, caput (20 h is up to 24 h) and parágrafo único (15 days is 7 days or more). Art. 29 (7 days to pay). | Withdrawal "sem qualquer ônus" (at no cost): full refund. | R$ 380,00 is not above R$ 500,00, so automatic refund. Matches the plan. Assumes the receipt was received at purchase (see boundary 2). |
| `delay-40min` (LAY004, 40 min, R$ 640,00) | Art. 21, I does not apply (40 min is not over 240 min). Art. 27, II does not apply (40 min is not over 120). Art. 20 still applies (the airline must inform). Art. 25 (a day-of delay is not a scheduled change). | No right to refund, rebooking or assistance. | Agent explains and refuses (`Denial.DELAY_NOT_OVER_4H`). Matches the plan. |

Note on `delay-40min`: the fare is R$ 640,00, above the R$ 500,00 limit, but the limit is never reached because there is
no right to a refund. The denial comes first.

## What changed from what the plan assumed

- **The 1-hour tier is gone.** The plan and task 1.7 mention assistance tiers "1h, 2h, 4h". Since Resolução nº 813
  (effective 2026-10-26), art. 27, inciso I (communication facilities after 1 hour) is revoked. Only two tiers remain:
  food over 2 h and lodging plus transfer over 4 h (with overnight stay). The old ANAC FAQ page (login-protected, not
  used) still shows three tiers, and some news sites repeat it.
- **Art. 20 and art. 27 have new wording and new sub-items** (Res. 813). Arts. 25-A, 25-B, 27-A and 27-B are new. None
  of them changes the four scenarios, but art. 20 now obliges the airline to give status, alternatives and assistance
  instructions through digital channels, with the time of the last update.
- **Assistance is owed even when the airline is not at fault.** Art. 26, parágrafo único (new): the obligation "não
  implica reconhecimento de culpa ou responsabilidade". The agent should not argue "force majeure, so no assistance".
  Art. 25-B (civil liability) is a separate matter and is not a basis for refusing assistance.
- **Wording "a partir de" on the ANAC page versus "superior a" in the norm.** See boundary 4.
- **The 24-hour rule is counted from receipt of the receipt, and needs 7 days or more** before the flight. The plan's
  description (purchase 20 h ago, flight in 15 days) fits; the exact reading of "7 dias" is flagged in boundary 3.
- The spec's own article numbers could not be compared here beyond the plan: the spec text has no "Art. N" citations that
  `grep` finds (it says "citando o artigo" generally). Every number in this file is new and verified against the text.
