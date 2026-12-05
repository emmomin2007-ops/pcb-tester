# Fichas térmicas do pcbsim

Uma ficha `[[termico]]` diz como aquece um **encapsulamento** (ou uma peça concreta,
pelo MPN). A câmara térmica do pcbsim (`src/pcbsim/termica.py`) usa-a para passar a
potência de cada peça (da solução DC da placa, `dc.py`) a temperatura:

    T = T_ambiente + P · θJA

Campos:

- `id`, `descricao`;
- `reconhecer`: listas de expressões regulares para `footprint` (nome do footprint
  do KiCad, com ou sem biblioteca) e/ou `valor` (valor ou MPN), como nas fichas de
  peças. `prioridade` desempata (uma ficha por MPN deve ganhar à do encapsulamento);
- `theta_ja_c_w`: resistência térmica junção-ambiente (°C/W);
- `theta_jc_c_w` (opcional): junção-caixa, para a grelha térmica que vem depois;
- `t_max_c`: temperatura máxima (junção, ou do corpo nas resistências);
- `p_max_w` (opcional): potência máxima a 70 °C (resistências, LEDs);
- `fonte`: de onde vêm os valores (datasheet, norma). Os valores do pcbsim são
  **típicos** por encapsulamento; quando a datasheet da peça dá outro θJA, escreve
  uma ficha por MPN (prioridade mais alta) na biblioteca do projeto ou do utilizador.

Nas resistências SMD, θ sai da curva de derating: potência nominal a 70 °C e zero a
155 °C, logo θ = (155 − 70) / P_nominal.

Ordem de procura (o mesmo id: a seguinte ganha): esta pasta, a do utilizador
(`~/.pcbsim/biblioteca/termicos/`) e a do projeto (`<projeto>/pcbsim-biblioteca/termicos/`).
