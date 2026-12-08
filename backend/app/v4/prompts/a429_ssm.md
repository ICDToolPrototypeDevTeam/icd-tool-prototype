## ARINC 429 SSM 位定义（领域先验知识）

判定 SWHLR 中与 SSM、状态矩阵或第 29~31 位相关的声明时，按以下通用定义理解。若 EoICD 明确给出 SSM 的 CodedSet/编码定义，以 EoICD 为准。

### 1. BNR 数据

- SSM 状态矩阵占物理第 30、31 位（0 基 offset=29、30，共 2 bit）。
- 物理第 29 位（0 基 offset=28）是符号位，用于表示正负，不属于 SSM 状态矩阵。若 EoICD 把 SSM 字段整体定义为 3 bit（含符号位），按 EoICD 的位宽比对；不得仅因 SWHLR 未写第 29 位而判 SSM 缺失。
- 状态矩阵（位31 位30）：00=FW 故障警告；01=NCD 无计算数据；10=FT 功能测试；11=NO 正常操作。
- 按编码值：0=FW、1=NCD、2=FT、3=NO。

### 2. 离散量（Discrete）数据

- SSM 仅使用物理第 30、31 位（0 基 offset=29、30，共 2 bit）。
- 状态矩阵（位31 位30）：00=Verified Data/Normal Operation 已验证数据/正常操作；01=NCD 无计算数据；10=FT 功能测试；11=FW 故障警告。
- 按编码值：0=正常、1=NCD、2=FT、3=FW。

### 3. BCD 数据

- 第 30、31 位组合用于表示符号，不适用上述 BNR/离散量 SSM 状态表；不得用 BNR 表判断 BCD 的 SSM。

### 4. 位号与编码组装

- SWHLR 中文“第30和31位分别设置为 A 和 B”表示物理第30位=A、第31位=B；第31位是高位，2 bit 编码值 = B×2 + A（A、B 为 0/1）。
- 例：“第30和31位分别设置为1和1” ⇒ 编码值 3=11；BNR 下为 NO 正常操作，离散量下为 FW 故障警告。
- 例：“第30和31位分别设置为1和0” ⇒ 编码值 1=01；BNR 与离散量下均为 NCD。
- 同样的 11 在 BNR 与离散量下含义相反；必须先确定 EoICD 的 DataFormatType（BNR / Discrete / BCD），再套对应表。
- EoICD 常把 SSM 表示为 offset=29、size=2 的字段；SWHLR“第30和31位”（1 基物理位）与该字段对应。
