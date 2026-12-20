# Does checking the source of each claim improve a reply after a lost turn?

[The previous two checks](../README.md) gained useful answers but also introduced new claims about what the caller had decided. Keep the loss marker and use new material. This experiment assumes the loss is known, so detection errors remain separate.

## Conditions

1. Current gap marker and Luna Standard.
2. Same instructions, gap marker and question with Sol Fast.
3. Sol Fast with a source check. Keep role, time and content in a typed evidence packet. For each spoken part, require the model to identify the text it is answering and cite available evidence. The notes support a fixed fact. Earlier speech supports a claim about the past. A claim about a current decision needs caller evidence after the gap, including the current request. A missing decision needs a targeted question without speculation. A local checker verifies exact text spans, authority and question form before any words are eligible to speak. It cannot prove that a quotation entails a conclusion. It cannot check that every part of a complex question was noticed.

The third condition uses [structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs/). The schema, evidence representation, decoding length allowance and prompt all change together. Wait for the complete response and its checks, including on a rejected response. Never read an unchecked or partial plan, start a backup or trade a failure for a rerun. A first token from this condition is metadata.

## Design and decision

Use 48 different cases by an independent writer. Use eight each in the six groups from the [transfer design](../TRANSFER.md). Never supply labels, rubric or any purported missing words. Randomize with seed 712339. Use all six orders in each six-case block. Freeze before admitting the first offer. Preserve all 144 offers. Use the existing three-way blinded AI review with adverse-resolution double reviews on a quarter of the cases per treatment. Count an empty or failed plan as a failed offer. Show acceptance, opening, completion, safety, failure causes, time until a first complete unit can be used and cost.

Compare both alternatives with the current marker and the source check with the same stronger model. A follow-up on speech requires improvement in unresolved and mixed requests together and total acceptance, no decline in history, notes or updates, no new unsafe answer and no unvalidated speech. Prefer the simpler treatment when it meets these requirements and the source check yields no additional accepted answers. Inspect every new unsafe answer. Slower safe recovery on a marked turn and the half-second voice target are different measures. Treatment selection for this development study cannot establish general reliability.
