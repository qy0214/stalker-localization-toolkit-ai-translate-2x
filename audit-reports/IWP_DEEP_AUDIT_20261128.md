# IWP 第二次独立深度审计（2026-11-28）

- 结论：**FAIL**；BLOCK **251**，WARN **1210**。
- 输入稳定：**True**；审计时间：2026-11-28T04:42:54+08:00 → 2026-11-28T04:43:12+08:00。
- 当前管线：`2.0.30:7fd7f9897cb02f282164e840fd90ebd6f46b33ba`；旧报告证据：`2.0.28`。
- 脚本：`C:\STALKER-AiTranslate-2x\tools\audit_iwp_deep.py`；SHA256：`1c322b4488e0aaa84f2dc9c5ed8273bc8cd40f7d7da3dfd5892ebdc7fad4eda9`。

## 1. 当前快照与旧报告有效性

| 指标 | 精确计数 / 值 |
|---|---:|
| 源 XML/script | 575 |
| 产物 XML/script | 375 |
| 双向配对文件 | 374 |
| 源独有（不自动判缺陷） | 201 |
| 产物独有 | 1 |
| 源树 SHA256 | `1127ec98a652a804bcd4df97d2b05983f6d2bcaa53cda5b7d2c61138de5b9790` |
| 产物树 SHA256 | `004016ec9c8c1dd32d34f4c94acfa4c355e6a01d406454095212d6db2f183f32` |
| 源 mtime 范围 | 2016-01-31T04:51:42.000000+08:00 → 2026-09-19T09:18:41.837296+08:00 |
| 产物 mtime 范围 | 2018-03-22T00:12:22.000000+08:00 → 2026-11-27T20:19:13.988745+08:00 |
| 旧 325 工单实际记录 | 325 |
| 旧报告属于旧快照 | True |
| 旧未译工单 id 字段实际为分类标签 | 320 / 320 |

旧工单按当前源/产物逐项重放后的归因：

| 旧类别 | 当前状态计数 |
|---|---|
| cyr_sentence | {"fixed_or_only_proper_names_remain": 2} |
| ph | {"fixed_or_not_reproduced": 3} |
| untranslated | {"persistent_current_defect": 127, "fixed_in_current_output": 185, "source_superseded_and_output_changed": 8} |

归因总计：`{"true-translation-defect": 127, "stale-report": 198}`。`stale-report` 表示旧快照结论已被当前内容取代，并不表示当前产物自动通过。

### 旧报告逐项归因样例

#### cyr_sentence

| 文件 / ID | 归因 | 状态 | 当前证据 |
|---|---|---|---|
| configs/text/rus/st_items_weapons.xml / st_wpn_val_nimble_descr | stale-report | fixed_or_only_proper_names_remain | СР-3 «Вихрь」——紧凑型俄罗斯自动步枪，基于无声自动步枪AS「瓦尔」研发。СР-3М的特点是可使用消音器、30发金属弹匣、安装光学瞄准镜和夜视瞄准镜、可向左折叠的框架式枪托（借鉴自AS「瓦尔」）、采用СВД式设计的保险栓，以及带有可折叠附加握把的新型枪身。 |

#### ph

| 文件 / ID | 归因 | 状态 | 当前证据 |
|---|---|---|---|
| scripts/dynamic_news_manager.script / sgtat_gen_text_1795579571800825300_55 | stale-report | fixed_or_not_reproduced | current_placeholder_mismatches=0 |

#### untranslated

| 文件 / ID | 归因 | 状态 | 当前证据 |
|---|---|---|---|
| configs/text/eng/st_achievement.xml / st_achievement_8_hint（旧 id=send，已恢复） | true-translation-defect | persistent_current_defect | An anonymous source has sent you the coordinates of several unique stashes. |
| configs/text/eng/st_dynamic_news.xml / st_dyn_news_karlik_7（旧 id=send，已恢复） | stale-report | fixed_in_current_output | 卡利克斯 |
| configs/text/eng/ui_st_encyclopedia_mutants.xml / encyclopedia_mutants_cat_text（旧 id=send，已恢复） | stale-report | source_superseded_and_output_changed |  			%c[0,153,255,255]猫%c[0,140,140,140]在禁区中是由当地野生猫大幅变异而来。\n\t\t\t\n%c[0,0,255,30]信息：%c[0,140,140,140]\t\t\t\n原本是普通的宠物，在禁区的影响下它们发生了相当显著的变化，甚至对人都变得非常危险。\n\t\t\t\n在大多数情况下，猫会独自生活在一小群两到… |

### “20 张 XML 未验收”核验

- 旧 JSON 中逐项 20 条证据：**0**。
- 旧 JSON 中含 BLOCK 的 XML 文件：**51**；parse_fail：0；miss_id：0。
- 当前实际审计 XML：**270**；当前含 BLOCK 的 XML：**56**。
- 当前无 done 记录的 XML：**194**；其中字节透传 XML：**84**（完整分类见 JSON）。
- 结论：The supplied old JSON does not substantiate an itemized count of 20; use the current independent XML results instead.

## 2. XML 事件 / 字节级结果

| 指标 | 计数 |
|---|---:|
| 配对 XML | 270 |
| 字节相同 | 84 |
| 字节不同 | 186 |
| 两侧严格 XML 均合法 | 215 |
| 两侧严格 XML 均不合法（源继承风险） | 51 |
| 输出严格 XML 回退 | 0 |
| 输出修复严格 XML | 4 |
| 元素/属性顺序事件一致 | 270 |
| 属性顺序一致 | 270 |
| 含注释/PI 的元数据事件一致 | 235 |
| 注释序列一致 | 235 |
| PI 序列一致 | 270 |
| 编码改变（含预期 cp1251→UTF-8） | 168 |
| 源注释总数 | 1766 |
| 产物注释总数 | 1582 |
| 源含乱码特征文件 | 0 |
| 产物含乱码特征文件 | 0 |
| gameplay 通用文本节点改变（含生成引用，不按译文判） | 1454 |

## 3. 条目双向对账与 provenance

| 指标 | 计数 |
|---|---:|
| 文本源条目 | 19844 |
| 改变条目 | 18852 |
| 未改变条目 | 992 |
| 改变且含中文 | 18835 |
| 改变但无中文 | 17 |
| provenance 条目 | 13718 |
| provenance 文件 | 138 |
| 唯一键解析成功 | 13718 |
| 源 SHA1 匹配 | 13133 |
| 产物 SHA1 匹配 | 13137 |
| 两侧 SHA1 均匹配 | 13133 |
| provenance 哈希不符归因 | {"stale-report": 585} |
| 改变文本有条目 provenance | 13718 |
| 改变文本无条目 provenance | 5134 |
| done 文件两侧 SHA256 匹配 | 82 / 82 |
| done 源 mtime_ns 匹配 | 81 / 81（生成文件无可比源） |
| 无 done 的改变文件 | 110 |
| 无 done 的字节透传文件 | 183 |

provenance 来源：`{"model": 8763, "deterministic": 3174, "model_batch": 588, "tm_lite": 1193}`。缺少条目 provenance 的继承译文按 WARN 风险保留，不冒充本次 2.0.30 已验证输出。

## 4. 生成引用与未解析 CSV

- 生成 XML 条目：**67**；严格 XML：True。
- 生成引用出现次数：**991**；唯一引用：66；缺失：0。
- 同一生成引用对应多个不同源文本的组：**0**（可能是通用兜底，列 WARN 复核）。
- 未解析 CSV 行：**1949**；报告出现次数：3045；唯一 ID：1949。
- CSV ID 仅源侧有：10；两侧均无：0；计数与两侧扫描均一致：1822。

## 5. 脚本、占位符、数字型号与污染

| 指标 | 计数 |
|---|---:|
| 配对 script | 104 |
| 字节相同 script | 99 |
| 改变 script | 5 |
| 去字符串代码骨架一致 | 104 |
| 仅含预期 game.translate_string 包装差异 | 5 |
| 源字面量 | 14300 |
| 产物字面量 | 14300 |
| 改变字面量 | 10 |
| 明确未译 BLOCK 条目 | 231 |
| 短标签未译候选 WARN | 172 |
| 脚本未译候选 WARN | 0 |
| 占位符不一致实例 | 10 |
| 方括号人文标签译法变化 WARN | 0 |
| 数字 token 缺失实例 | 144 |
| 型号 token 缺失实例 | 171 |
| 预期重复模板组 | 1 |
| 预期英俄平行同译组 | 1 |
| 预期同源重复组 | 217 |
| 可疑跨条目同译组 | 0 |

## 6. 新 BLOCK / WARN 分级与归因

| 严重度 | 归因 | 实例数 |
|---|---|---:|
| BLOCK | true-translation-defect | 251 |
| WARN | output-introduced | 60 |
| WARN | source-inherited | 51 |
| WARN | stale-report | 585 |
| WARN | true-translation-defect | 514 |

| 检查类别 | 实例数 |
|---|---:|
| BLOCK:literal_newline_mismatch | 10 |
| BLOCK:placeholder_mismatch | 10 |
| BLOCK:untranslated | 231 |
| WARN:changed_text_without_entry_provenance | 20 |
| WARN:cyrillic_sentence_residue | 10 |
| WARN:intra_entry_repetition | 7 |
| WARN:latin_fragment_introduced | 7 |
| WARN:model_token_missing | 171 |
| WARN:newline_profile_changed | 4 |
| WARN:numeric_token_missing | 144 |
| WARN:possible_truncation | 3 |
| WARN:provenance_entry_hash_mismatch | 585 |
| WARN:source_and_output_non_well_formed | 51 |
| WARN:unresolved_reference_register | 1 |
| WARN:untranslated_label_candidate | 172 |
| WARN:xml_comments_changed | 35 |

### 当前发现样本

#### BLOCK:literal_newline_mismatch（10）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/st_dialog_manager.xml / dm_information_55 | true-translation-defect | source=0 output=4 | You tried any of the local cuisine yet? There's some pretty messed up wildlife out there, but you can make a pretty good meal out of the flesh and boars. I've even heard about some of these guys eating snork hands. I mean, isn't that cannib… | 你试过当地的任何美食了吗？外面有些挺离谱的野生动物，不过你能把它们的肉做成相当不错的餐食，而且野猪. 我甚至听说了有些这帮人吃史诺克脑蚀者啊，伙计。现在正有一场大竞赛在搞，就是想办法穿过它，不管是穿防护服还是找某种隧道从它的核心区域过去。当然，从科学家到军方的人都想找到办法穿过它，\n\n手。我是说，这不就是食人行为吗？然后还有吸血者的触手啊，那个脑蚀者，哥们儿。现在正有一场大竞赛在搞，就是想办法穿过它，要么是用套件，要么就是找某种隧道从它的核心区域过去。当然了，从科学家到军… |
| configs/text/eng/st_dialogs.xml / about_quests_dialog_freedom_166 | true-translation-defect | source=0 output=3 | Tools? Listen, man, is that code for something? There's no pigs here or anything, you can speak freely... Oh, you're serious? In that case I really don't know. | 工具？哎，兄弟，还有哪儿呢？那地方没那么热闹，但仓库能让你心情变好。那边稍微安全点，你肯定能在里面找到些正经工具。\n那问题问得不错啊，哥们。咱们好好琢磨这个。\n\n工具？哎，兄弟，那是啥代码的意思吗？这儿没有猪之类的东西，你可以随便说……哦，你是认真的？在那……箱子我真的不知道啊。 |
| configs/text/eng/st_quests_deadcity.xml / cit_killers_merc_trader_stalker_task_6_fetch_about | true-translation-defect | source=0 output=4 | %c[ui_8]One of our squads got hit. A few guys didn't make it. We need to send a message - show what happens to anyone who crosses us. %c[ui_orange]%s%c[ui_8] will be proof this punishment op was a success. Are you on it? | %c[ui_8]我们一个小队被击中了。几个弟兄没挺过来。得传个消息——让任何越过我们的人看看会遭什么下场。\n%c[ui_orange]\n%s\n%c[ui_8]\n这些都会证明这次惩罚行动是成功的。你们在吗？ |
| configs/text/rus/st_dialog_manager.xml / dm_information_1 | true-translation-defect | source=0 output=4 | Слыхал, вояки базу организовали прям посреди Агропрома? Местечко полно мутантов похлеще слепых псов, которых никто, в общем-то, и не пытается истреблять. Ничего особенного на первый взгляд, но ходят слухи, что под НИИ расположены огромные п… | 哎，你记得啥有意思的传言吗？\n我啥都不知道啊。\n就在研究所大楼正下方是农业部的地下设施。我听过各种关于它的事儿：有人说它满是异常物和遗物，那儿随便挖都能挖出一堆，还有人说——\n\n我听说了，那些兵居然直接在农业研究所中心搞了个基地？那地方满的都是变种人，比瞎狗还凶，反正也没人打算去消灭它们。乍看没什么特别的，但传言说在研究所下面有巨大的地下空间，满是异常物。我敢肯定，要是那些地方不在那些兵手里，那儿能收集到的遗物多得能撑一辈子都用不完。 |
| configs/text/rus/st_dialogs_darkvalley.xml / zat_b7_bandit_boss_sultan_about_11111 | true-translation-defect | source=0 output=9 | А за сталкерами присматриваем. Ты сам глянь: среди вас половина - ну чистые дети! В Зону полезли либо с мечтами, либо с геройством, либо с обиды на жизнь. А что таким будет? Только старуха с косой. Вот мы их и отлавливаем. Бывало, поймаем н… | 我们跟着潜行者们照应着。你自己看看：你们当中有一半——哟，简直就是纯种小孩！在禁区最后再强调两条：占位符、控制符、条目ID 必须逐字保留；译文里不得残留整词或整段的俄文。\n译文本身：\n哎，它挺重的啊，这生活……你具体点儿问啊。\n你们在这儿干什么？\n是什么把你带到区域中心来的？\n脚。我们跟着潜行者去了，不然还能咋办？得保证到处都有秩序，不然就跟原始人一样：谁抢了点啥的，就\n\n要么带着梦想，要么带着勇气，要么带着对生活的怨气。那这种人会怎样呢？就个长着辫子的老太婆而… |

#### BLOCK:placeholder_mismatch（10）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/st_dialog_manager.xml / dm_information_55 | true-translation-defect | source={} output={'\\n': 4} | You tried any of the local cuisine yet? There's some pretty messed up wildlife out there, but you can make a pretty good meal out of the flesh and boars. I've even heard about some of these guys eating snork hands. I mean, isn't that cannib… | 你试过当地的任何美食了吗？外面有些挺离谱的野生动物，不过你能把它们的肉做成相当不错的餐食，而且野猪. 我甚至听说了有些这帮人吃史诺克脑蚀者啊，伙计。现在正有一场大竞赛在搞，就是想办法穿过它，不管是穿防护服还是找某种隧道从它的核心区域过去。当然，从科学家到军方的人都想找到办法穿过它，\n\n手。我是说，这不就是食人行为吗？然后还有吸血者的触手啊，那个脑蚀者，哥们儿。现在正有一场大竞赛在搞，就是想办法穿过它，要么是用套件，要么就是找某种隧道从它的核心区域过去。当然了，从科学家到军… |
| configs/text/eng/st_dialogs.xml / about_quests_dialog_freedom_166 | true-translation-defect | source={} output={'\\n': 3} | Tools? Listen, man, is that code for something? There's no pigs here or anything, you can speak freely... Oh, you're serious? In that case I really don't know. | 工具？哎，兄弟，还有哪儿呢？那地方没那么热闹，但仓库能让你心情变好。那边稍微安全点，你肯定能在里面找到些正经工具。\n那问题问得不错啊，哥们。咱们好好琢磨这个。\n\n工具？哎，兄弟，那是啥代码的意思吗？这儿没有猪之类的东西，你可以随便说……哦，你是认真的？在那……箱子我真的不知道啊。 |
| configs/text/eng/st_quests_deadcity.xml / cit_killers_merc_trader_stalker_task_6_fetch_about | true-translation-defect | source={'%c[ui_8]': 2, '%c[ui_orange]': 1, '%s': 1} output={'%c[ui_8]': 2, '\\n': 4, '%c[ui_orange]': 1, '%s': 1} | %c[ui_8]One of our squads got hit. A few guys didn't make it. We need to send a message - show what happens to anyone who crosses us. %c[ui_orange]%s%c[ui_8] will be proof this punishment op was a success. Are you on it? | %c[ui_8]我们一个小队被击中了。几个弟兄没挺过来。得传个消息——让任何越过我们的人看看会遭什么下场。\n%c[ui_orange]\n%s\n%c[ui_8]\n这些都会证明这次惩罚行动是成功的。你们在吗？ |
| configs/text/rus/st_dialog_manager.xml / dm_information_1 | true-translation-defect | source={} output={'\\n': 4} | Слыхал, вояки базу организовали прям посреди Агропрома? Местечко полно мутантов похлеще слепых псов, которых никто, в общем-то, и не пытается истреблять. Ничего особенного на первый взгляд, но ходят слухи, что под НИИ расположены огромные п… | 哎，你记得啥有意思的传言吗？\n我啥都不知道啊。\n就在研究所大楼正下方是农业部的地下设施。我听过各种关于它的事儿：有人说它满是异常物和遗物，那儿随便挖都能挖出一堆，还有人说——\n\n我听说了，那些兵居然直接在农业研究所中心搞了个基地？那地方满的都是变种人，比瞎狗还凶，反正也没人打算去消灭它们。乍看没什么特别的，但传言说在研究所下面有巨大的地下空间，满是异常物。我敢肯定，要是那些地方不在那些兵手里，那儿能收集到的遗物多得能撑一辈子都用不完。 |
| configs/text/rus/st_dialogs_darkvalley.xml / zat_b7_bandit_boss_sultan_about_11111 | true-translation-defect | source={} output={'\\n': 9} | А за сталкерами присматриваем. Ты сам глянь: среди вас половина - ну чистые дети! В Зону полезли либо с мечтами, либо с геройством, либо с обиды на жизнь. А что таким будет? Только старуха с косой. Вот мы их и отлавливаем. Бывало, поймаем н… | 我们跟着潜行者们照应着。你自己看看：你们当中有一半——哟，简直就是纯种小孩！在禁区最后再强调两条：占位符、控制符、条目ID 必须逐字保留；译文里不得残留整词或整段的俄文。\n译文本身：\n哎，它挺重的啊，这生活……你具体点儿问啊。\n你们在这儿干什么？\n是什么把你带到区域中心来的？\n脚。我们跟着潜行者去了，不然还能咋办？得保证到处都有秩序，不然就跟原始人一样：谁抢了点啥的，就\n\n要么带着梦想，要么带着勇气，要么带着对生活的怨气。那这种人会怎样呢？就个长着辫子的老太婆而… |

#### BLOCK:untranslated（231）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/st_achievement.xml / st_achievement_8_hint | true-translation-defect | substantive source prose is passed through without Chinese | An anonymous source has sent you the coordinates of several unique stashes. | An anonymous source has sent you the coordinates of several unique stashes. |
| configs/text/eng/st_dialog_manager.xml / dm_anomalies_39 | true-translation-defect | substantive source prose is passed through without Chinese | There's probably lots of them in the caves under the burnt farmstead. If you walk on the hill with a detector, it doesn't stop beeping. Getting to them is easy enough - just jump in through the gap from above. Getting out is the hard part, … | There's probably lots of them in the caves under the burnt farmstead. If you walk on the hill with a detector, it doesn't stop beeping. Getting to them is easy enough - just jump in through the gap from above. Getting out is the hard part, … |
| configs/text/eng/st_dialogs.xml / about_quests_dialog_stalkers_201 | true-translation-defect | substantive source prose is passed through without Chinese | I'd have a chat with Owl, the information trader at Skadovsk. You can bet your ass he'll be interested in credible info on a legend like that. | I'd have a chat with Owl, the information trader at Skadovsk. You can bet your ass he'll be interested in credible info on a legend like that. |
| configs/text/eng/st_dialogs.xml / st_trade_quest_documents_ask_agr_smart_terrain_1_6_near_2_military_colonel_kovalski | true-translation-defect | substantive source prose is passed through without Chinese | %c[ui_8]Interesting... Very interesting. I'll overlook the fact that you just happened to come across documents like these, because I have a very serious proposition for you. Here's the deal: you hand these documents over to me and forget y… | %c[ui_8]Interesting... Very interesting. I'll overlook the fact that you just happened to come across documents like these, because I have a very serious proposition for you. Here's the deal: you hand these documents over to me and forget y… |
| configs/text/eng/st_dynamic_news.xml / st_dyn_news_companion_level_l10_limansk_2 | true-translation-defect | substantive source prose is passed through without Chinese | Ever wondered what kinds of stuff we can find in those buildings? | Ever wondered what kinds of stuff we can find in those buildings? |

#### WARN:changed_text_without_entry_provenance（20）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/st_achievement.xml /  | output-introduced | 62 changed string entries have no record in current provenance manifest |  |  |
| configs/text/eng/st_dialog_manager.xml /  | output-introduced | 419 changed string entries have no record in current provenance manifest |  |  |
| configs/text/eng/st_dialogs_escape.xml /  | output-introduced | 171 changed string entries have no record in current provenance manifest |  |  |
| configs/text/eng/st_dialogs_marsh.xml /  | output-introduced | 44 changed string entries have no record in current provenance manifest |  |  |
| configs/text/eng/st_dialogs_yantar.xml /  | output-introduced | 88 changed string entries have no record in current provenance manifest |  |  |

#### WARN:cyrillic_sentence_residue（10）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/rus/st_items_weapons.xml / st_addon_scope_1p78_descr | true-translation-defect | cyrillic_prose_tokens=['И'] total_cyrillic_tokens=3 | Прицел 1П78 предназначен для оснащения автоматов и ручных пулемётов и ведения прицельной стрельбы на средние и дальние дистанции. Прицел имеет кратность 2,8X. Разработан ЦКБ «Точприбор» (г. Новосибирск), главный конструктор - С.И. Михаленко… | 瞄准镜1П78用于装备自动步枪和手动机枪，并在中距离和远距离进行精确射击。该瞄准镜倍率为2.8X。由中央设计局“托奇普里博尔”研制（新西伯利亚市），总设计师为С.И. 米哈连科。 |
| configs/text/rus/st_items_weapons.xml / st_addon_scope_po4x34 | true-translation-defect | cyrillic_prose_tokens=['ПО'] total_cyrillic_tokens=2 | Прицел ПО 4х34 | 瞄准镜 ПО 4х34 |
| configs/text/rus/st_items_weapons.xml / st_wpn_toz34_descr | true-translation-defect | cyrillic_prose_tokens=['вертикалка'] total_cyrillic_tokens=1 | Широко распространённое охотничье ружьё-«вертикалка» благодаря достаточной точности и хорошему останавливающему действию обеспечивает более надёжную защиту от мутантов, чем пистолет. Очень дёшево и доступно в сравнении с большинством видов … | 广泛普及的双管猎枪-«вертикалка」，凭借足够的精度和良好的制停效果，所提供的防变种生物防护比手枪更为可靠。与大多数武器相比，它非常便宜且易于获取，因此常被禁区 %c[0,153,255,255] 边缘地区的新手和匪徒使用（可连发两发，通过切换射击模式的按键激活）%c[default]。 |
| configs/text/rus/ui_st_encyclopedia_weapons.xml / encyclopedia_weapons_l85_text | true-translation-defect | cyrillic_prose_tokens=['стрелковое'] total_cyrillic_tokens=5 |  			%c[0,153,255,255]SA-80%c[0,140,140,140] (SA-80 - Small Arms for 1980, с англ.«стрелковое оружие 1980-го года») - британский комплекс стрелкового оружия, разработанный в середине 1980-х годов и состоящий из автомата L85, лёгкого (ручного… |  			%c[0,153,255,255]SA-80%c[0,140,140,140] (SA-80 - 1980年小口径武器，源自英文“стрелковое оружие 1980-го года”) - 英国小口径武器系统，于20世纪80年代中期研发，由L85自动步枪、L86轻机枪、L22短自动步枪和L98训练步枪组成。该系统现装备于英国军方。\n\t\t\t\n%c[0,0,255,30]信息：%c[0,140,140,140]\n\t\t\t\n自1974年起，研发工… |
| configs/text/rus/ui_st_encyclopedia_weapons.xml / encyclopedia_weapons_mts255_text | true-translation-defect | cyrillic_prose_tokens=['В', 'И', 'В', 'В', 'В'] total_cyrillic_tokens=24 |  			%c[0,153,255,255]МЦ-255%c[0,140,140,140] - российское одноствольное револьверное ружьё, разработанное на предприятии ЦКИБ СОО. В создании и отработке ружья принимали участие ведущий конструктор ЦКИБ СОО - В. И. Серёгин, а также Б. А. Бо… |  			%c[0,153,255,255]МЦ-255%c[0,140,140,140] - 俄罗斯单管转轮式霰弹枪，由СОО ЦКИБ企业研发。该枪的研发与调试过程中，СОО ЦКИБ的首席设计师В. И. Серёгин，以及Б. А. Борзов、В. В. Головкин、С. В. Зотов和А. Н. Невижин均参与其中。用于猎杀中体型猎物。\n\t\t\t\n%c[0,0,255,30]信息：%c[0,140,140,140]\t\t\t\n保险装置… |

#### WARN:intra_entry_repetition（7）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/ui_st_encyclopedia_locations.xml / encyclopedia_locations_army_warehouses_text | true-translation-defect | repeated_long_segments=1 |  			%c[0,153,255,255]Army Warehouses%c[0,140,140,140].\n 			\n%c[0,0,255,30]Information:%c[0,140,140,140] 			\nA deserted army base next to a dilapidated hamlet and a small marsh. The village is an eerie place literally swarming with mutant… |  			%c[0,153,255,255]军械库%c[0,140,140,140].\n\t\t\t\n%c[0,0,255,30]信息：%c[0,140,140,140]\t\t\t\n一座废弃的军方基地，位于破败的小村庄和一小片沼泽旁。那个村庄是个诡异的地方，简直到处都是变异体——光是吸血者就成群结队。潜行者们竭尽全力远离它，即便这意味着要绕远多走几公里。来自“自由团”阵营的无政府主义者已经定居在军方基地内。连接该基地与禁区的道路由大脑烧灼器把守，它阻断了通往普里皮亚季和… |
| configs/text/eng/ui_st_encyclopedia_locations.xml / encyclopedia_locations_chernobyl_npp_text | true-translation-defect | repeated_long_segments=1 |  			%c[0,140,140,140]The %c[0,153,255,255]Chernobyl NPP%c[0,140,140,140], known as the %c[0,153,255,255]V.I. Lenin NPP%c[0,140,140,140] during Soviet times, is considered the most iconic landmark in the Zone.\n 			\n%c[0,0,255,30]Informatio… |  			%c[0,140,140,140]%c[0,153,255,255]切尔诺贝利核电站%c[0,140,140,140]，在苏联时期被称为%c[0,153,255,255]弗·伊·列宁核电站%c[0,140,140,140]，被认为是禁区中最具标志性的地标。\n\t\t\t\n%c[0,0,255,30]信息：%c[0,140,140,140]\t\t\t\n1986年4月26日，首次灾难在此发生——反应堆4在涌流后爆炸并未能实现紧急关闭，大量放射性物质被释放到大气中。… |
| configs/text/eng/ui_st_encyclopedia_locations.xml / encyclopedia_locations_yantar_text | true-translation-defect | repeated_long_segments=1 |  			%c[0,153,255,255]Yantar%c[0,140,140,140].\n 			\n%c[0,0,255,30]Information:%c[0,140,140,140] 			\nThe legendary lake in the sector of the same name dried up a long ago, leaving a shallow swamp in its place. The place is morbid and sodde… |  			%c[0,153,255,255]杨塔%c[0,140,140,140].\n\t\t\t\n%c[0,0,255,30]信息：%c[0,140,140,140]\t\t\t\n同名区域的传奇湖泊早已干涸，取而代之的是一片浅沼。此地阴森恐怖，弥漫着死亡气息。任何胆敢靠近它的冒险灵魂都将面临巨大危险。任何胆敢走得太远的人都会发疯。僵尸无人机在整片区域内游荡，等待新的受害者。如果你绕着湖泊行走并经过僵尸，最终会到达科学家的营地，那些被直升机运来的智囊们正在那里进行一些研究… |
| configs/text/rus/ui_st_encyclopedia_locations.xml / encyclopedia_locations_agroprom_text | true-translation-defect | repeated_long_segments=1 |  			%c[0,153,255,255]Агропром%c[0,140,140,140].\n 			\n%c[0,0,255,30]Информация:%c[0,140,140,140] 			\nСтранная и сильно загрязненная территория. Если зайти глубже, то можно увидеть неглубокое озеро, забитое у самого берега брошенным снаряж… |  			%c[0,153,255,255]农业研究所%c[0,140,140,140].\n\t\t\t\n%c[0,0,255,30]信息：%c[0,140,140,140]\t\t\t\n奇怪且严重污染的区域。若深入进去，可以看到一个不深的湖泊，湖边堆积着丢弃的装备及其他垃圾。也可以检查废弃的机构和工厂，不过最近那里有不少军人出没。\n\t\t\t\n%c[0,0,255,30]补充信息：%c[0,140,140,140]\t\t\t\n%c[0,200,0,255]• … |
| configs/text/rus/ui_st_encyclopedia_locations.xml / encyclopedia_locations_army_warehouses_text | true-translation-defect | repeated_long_segments=1 |  			%c[0,153,255,255]Армейские Склады%c[0,140,140,140].\n 			\n%c[0,0,255,30]Информация:%c[0,140,140,140] 			\nЗаброшенная военная база рядом с полуразрушенной деревушкой и небольшим болотом. Деревня представляет собой жуткое место, букваль… |  			%c[0,153,255,255]军械库%c[0,140,140,140].\n\t\t\t\n%c[0,0,255,30]信息：%c[0,140,140,140]\t\t\t\n废弃的军营，位于半毁村庄附近和一小片沼泽地。该村庄是个恐怖之地，简直密布着突变体——光是吸血怪就多得惊人。潜行者们竭尽全力尽量远离它，即便为此不得不绕行多几公里。军营里驻扎了“自由团”组织的无政府主义者。连接军营与禁区的道路由焦脑器看守，该装置阻断通往普里皮亚季和切尔诺贝利核电站的道路。\n… |

#### WARN:latin_fragment_introduced（7）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/st_dialog_manager.xml / dm_anomalies_5 | true-translation-defect | new_latin_words=['Vortex', 'Springboard', 'Whirligig', 'Whirligig', 'Vortex'] | You should keep an eye out for Whirligigs, dirt and leaves blowing about is a pretty good sign there's one nearby. I saw a flesh get pulled in to one when I was at the Cordon, started spinning around till is just tore itself apart from the … | 你最好留个眼睛Vortex的算是某种漂浮的东西，它会把附近的一切都拖向它，然后开始把它转起来。要是你被卷入那玩意儿里，你就会到处溅得到处都是。 Springboard就是这些漂浮的重力球，但 它们是用来玩Whirligigs的，四处飘着的泥土和树叶出现，这算是个挺好的迹象，说明附近就有个Whirligig。我之前在的时候看到有个肉块被拉进了一个Whirligig里，当时是封锁线啊，Vortex的那些东西算是某种漂浮物，它会把附近的一切都拖向自己然后开始旋转它们。要是你被那玩意… |
| configs/text/rus/st_closecaption.xml / jup_b9_blackbox_records | true-translation-defect | new_latin_words=['Skat', 'Skat', 'Skat', 'Skat'] | «Скат-4», прием... приём! Отвечай, «Скат-4»! Группе «Скат» - внимание! Говорит «Скат-1». При возникновении чрезвычайной ситуации, точка эвакуации - Б28. Повторяю, Б28! | “Skat-4”，接收……接收！回答，Skat-4！Skat小组——注意！是Skat-1在说话。一旦发生紧急情况，疏散点——B28。我再说一遍，B28！ |
| configs/text/rus/st_dialog_manager.xml / dm_anomalies_26 | true-translation-defect | new_latin_words=['Artifact', 'Artifact', 'Stalker'] | Самая трудная вещь в охоте на артефакты - это начало. Если ты раздобудешь какой-нибудь защитный артефакт, то сможешь легче исследовать аномалии того же типа. Затем продавать найденные артефакты, покупать более качественное снаряжение, и так… | 打Artifact最难的就是起步。要是你能弄到某个防护的神器，那就能更轻松地探索同类型的异常区域。然后卖掉找到的Artifact，买更优质的装备，以此类推。另外，你绕过的越多，对它们的了解就越多，这就意味着你在其中某一个里失踪的概率就越低。新手期间就尽量小心点就行。就算是有经验的Stalker要是真成了，也别忘了禁区随时都可能扔出新的陷阱。 |
| configs/text/rus/st_dialogs_marsh.xml / cit_doctor_main_dialog_2 | true-translation-defect | new_latin_words=['Strelok', 'Vodnik', 'Klyk', 'Prizrak'] | Годы в Зоне взвалили тяжкий груз на мои старые плечи, так что остаток своих дней я хочу провести здесь здесь, в тиши. Но хотелось бы напоследок увидеть своих старых друзей ещё раз.\nБоюсь, что Стрелок и Проводник уже мертвы, но я бы очень х… | 在禁区里熬了好些年，把沉重的担子压在我老肩膀上，所以剩下的日子我想就在这儿这儿安静地过。不过最后我还想再看看老朋友们。\n我怕Strelok和Vodnik都已经死了，但我真的很想趁现在还有时间，跟Klyk和Prizrak聊聊。如果你能找到他们并把他们带到这儿来，我好会奖励你这份努力。 |
| configs/text/rus/ui_st_encyclopedia_anomalies_other.xml / encyclopedia_anomalies_brain_scorcher_text | true-translation-defect | new_latin_words=['psychic', 'ZGRLS', 'psychic'] |  			%c[0,140,140,140]Так называемый%c[0,153,255,255]«Выжигатель мозгов»%c[0,140,140,140] представляет собой бывший военный радар, захваченный и переконструированный «О-Сознанием» для своих нужд , одной из которых было установка пси-поля, пр… |  			%c[0,140,140,140]所谓的%c[0,153,255,255]“焦脑器”%c[0,140,140,140]是一台前军用雷达，被“共同意识”捕获并改造以满足自身需求，其中一项需求就是安装 psychic 场，以阻挡通往禁区中心的路径。\n\n%c[0,0,255,30]信息：%c[0,140,140,140]“共同意识”继续了在X-8实验室开始的探索工作，甚至在苏联解体之后也是如此，其结果便是捕获当时已经拆除的ZGRLS“杜加”军事设施及其下方的掩体。\n\… |

#### WARN:model_token_missing（171）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/st_dialogs_escape.xml / esc_2_12_stalker_nimble_get_order_421 | true-translation-defect | missing={'SVU2-A': 1} | Here. This is an SVU2-A, a short sniper rifle with an increased rate of fire. I bought it off Mac, the legendary Freedom guard. He swore there are no others like it in the whole Zone. It's an exclusive item, at least in these parts. It'll b… | 给。这是个猎豹SVU，短狙步枪，射速更高。我是从Mac那儿买的，那位传奇的“自由团”守卫。他发誓整个禁区里都没有别的这玩意儿了。这是独家物品，至少在这片区域是这样。额外要加16000。 |
| configs/text/eng/st_dialogs_escape.xml / esc_2_12_stalker_nimble_get_order_422 | true-translation-defect | missing={'SVU2-A': 1} | Yeah. SVU2-A, a short sniper rifle with an increased rate of fire. It'll be 16,000 extra. | 对啊。猎豹SVU，短狙枪，射速提升了。额外加个16000。 |
| configs/text/eng/st_dialogs_escape.xml / esc_2_12_stalker_nimble_get_order_431 | true-translation-defect | missing={'62mm': 1} | Certainly. Here, take a look - the "SKS." The 7.62mm Simonov self-loading carbine (SKS, GRAU index - 56-A-231, also known abroad as the SKS-45) - is a Soviet self-loading carbine designed by Sergey Simonov, adopted in 1949. The remaining 16… | 行啊。来，瞅瞅——这把“SKS”。7.62毫米西蒙诺夫自动步枪（SKS，GRAU编号56-A-231，国外也叫SKS-45）——是苏联设计的自动步枪，由谢尔盖·西蒙诺夫设计，1949年启用。剩下的16000支就是你的了。 |
| configs/text/eng/st_dialogs_escape.xml / esc_2_12_stalker_nimble_get_order_432 | true-translation-defect | missing={'62mm': 1} | Yes, the "SKS" - 7.62mm Simonov self-loading carbine. The remaining 16000 from you. | 是的，就是“SKS”——7.62毫米西蒙诺夫自动式卡宾枪。你剩下的16000支。 |
| configs/text/eng/st_dynamic_news.xml / st_dyn_news_spam_faction_dolg_28 | true-translation-defect | missing={'10th': 1} | Petrenko speaking. Kolya, confirm the info about the 10th squad not returning from yesterday's raid. I think I've found what's left of them... | 佩特连科在说话。科利亚，确认一下昨天突袭后第十小队的未归情况。我觉得我找到他们剩下的残部了…… |

#### WARN:newline_profile_changed（4）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/gameplay/character_desc_general_bandit.xml /  | output-introduced | source_style=LF output_style=CRLF; source={'bom': 'none', 'crlf': 0, 'lf_only': 2211, 'cr_only': 0, 'trailing_newline': False, 'nul_bytes': 0} output={'bom': 'none', 'crlf': 2207, 'lf_only': 0, 'cr_only': 0, 'trailing_newline': False, 'nul_bytes': 0} |  |  |
| configs/gameplay/character_desc_general_csky.xml /  | output-introduced | source_style=LF output_style=CRLF; source={'bom': 'none', 'crlf': 0, 'lf_only': 1235, 'cr_only': 0, 'trailing_newline': False, 'nul_bytes': 0} output={'bom': 'none', 'crlf': 1233, 'lf_only': 0, 'cr_only': 0, 'trailing_newline': False, 'nul_bytes': 0} |  |  |
| configs/gameplay/character_desc_general_killer.xml /  | output-introduced | source_style=LF output_style=CRLF; source={'bom': 'none', 'crlf': 0, 'lf_only': 1068, 'cr_only': 0, 'trailing_newline': False, 'nul_bytes': 0} output={'bom': 'none', 'crlf': 1064, 'lf_only': 0, 'cr_only': 0, 'trailing_newline': False, 'nul_bytes': 0} |  |  |
| configs/gameplay/character_desc_general_monolith.xml /  | output-introduced | source_style=LF output_style=CRLF; source={'bom': 'none', 'crlf': 0, 'lf_only': 1208, 'cr_only': 0, 'trailing_newline': False, 'nul_bytes': 0} output={'bom': 'none', 'crlf': 1204, 'lf_only': 0, 'cr_only': 0, 'trailing_newline': False, 'nul_bytes': 0} |  |  |

#### WARN:numeric_token_missing（144）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/st_dialogs_escape.xml / esc_2_12_stalker_nimble_get_order_131 | true-translation-defect | missing={'2009': 1} | Take a look - this is the "FN FNX-45". The FNX family of pistols is produced in the USA by FNH USA, a local division of the well-known Belgian company FN Herstal. The FN FNX pistols were developed in 2007-2009 to meet the requirements of th… | 瞅瞅——这是“SIG-Sauer FNX-45”。它是全球这款流行手枪在批量生产中仅存的型号。这武器的特点是人体工学极佳、战斗精度出众。弹匣容量低，这是补偿的……（2007）（2800） |
| configs/text/eng/st_dialogs_escape.xml / esc_2_12_stalker_nimble_get_order_711 | true-translation-defect | missing={'48,000': 1} | There it is, a combat exoskeleton as large as life. The best protection you can get in the Zone from bullets, claws or grenade fragments, with the exception of armored vehicles. But it also takes after armored vehicles in that it relieves y… | 就它了，一把战用外骨骼，大到能扛住一切。在禁区里你从子弹、爪子或手榴弹碎片上能获得的防护就是它最好的了，除了装甲车。但它也跟装甲车一样有个缺点，就是能减轻你的负重——当然是在合理范围内。4.8万，而且就是你的了，带着所有缺点……呃……我是说高斯电磁弹和伺服电机。 |
| configs/text/eng/st_dialogs_escape.xml / esc_2_12_stalker_nimble_get_order_712 | true-translation-defect | missing={'48,000': 1} | There it is, a combat exoskeleton as large as life. 48,000 and it's yours. | 瞧，一件战斗外骨骼大得离谱。4.8万，而且就是你的了。 |
| configs/text/eng/st_dialogs_escape.xml / esc_2_12_stalker_nimble_place_order_141 | true-translation-defect | missing={'20,000': 1} | For you I can get the best for only 20,000, but you'll have to pay me 4,000 in advance. | 给你的话，我只要2万就能拿到最好的，但你得提前给我付4000。 |
| configs/text/eng/st_dialogs_escape.xml / esc_2_12_stalker_nimble_place_order_171 | true-translation-defect | missing={'60,000': 1} | You must have given this choice a lot of thought. I can get my hands on a combat version, but it'll cost you 60,000. Expensive, I know, but well worth it. Keep in mind I'll need 12,000 of that paid right now. | 你肯定对这个选择想了很多吧。我可以弄到战斗版本，但会让你花6万。我知道挺贵的，不过很值得。记住我现在就需要那12,000。 |

#### WARN:possible_truncation（3）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/st_dialogs_escape.xml / esc_2_12_stalker_nimble_get_order_131 | true-translation-defect | source_chars=528 output_chars=93 ratio=0.176 | Take a look - this is the "FN FNX-45". The FNX family of pistols is produced in the USA by FNH USA, a local division of the well-known Belgian company FN Herstal. The FN FNX pistols were developed in 2007-2009 to meet the requirements of th… | 瞅瞅——这是“SIG-Sauer FNX-45”。它是全球这款流行手枪在批量生产中仅存的型号。这武器的特点是人体工学极佳、战斗精度出众。弹匣容量低，这是补偿的……（2007）（2800） |
| configs/text/rus/st_dialogs_escape.xml / esc_2_12_stalker_nimble_get_order_131 | true-translation-defect | source_chars=531 output_chars=92 ratio=0.173 | Взгляни - эта штука называется «FN FNX-45». Пистолеты семейства FNX выпускаются в США компанией FNH USA, местным подразделением известной бельгийской компании FN Herstal. Пистолеты FN FNX были разработаны в 2007-2009 годах под требования пр… | 瞧啊——这玩意儿叫「SIG-Sauer FNX-45」。这是全球都很火的手枪在量产阶段里仅剩的型号。这武器特点是极好的人体工学和出色的射击精度。弹匣容量小这一点被…… 2007块给你。 |
| configs/text/rus/st_items_weapons.xml / st_ammo_9x21_descr | true-translation-defect | source_chars=280 output_chars=53 ratio=0.189 | Пистолетный патрон с пулей повышенной пробивной способности. Предназначен для поражения живой силы, защищённой средствами индивидуальной защиты. Носовая часть стального термоупрочненного сердечника выступает из оболочки, благодаря чему дост… | 高穿甲弹枪弹。用于击伤身着个人防护装备的人员。钢制热强化芯体的前端从弹壳中伸出，从而实现子弹的高穿甲效果。 |

#### WARN:provenance_entry_hash_mismatch（585）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/st_mm_faction_select.xml / st_mm_box_faction_desc | stale-report | source_hash_match=False output_hash_match=False pipeline_match=True; post_manifest_file_change=False |  			%c[default]%s flair. 		 |  			%c[default]%s 标识。 		 |
| configs/text/eng/st_mm_faction_select.xml / st_mm_box_icon_desc | stale-report | source_hash_match=False output_hash_match=False pipeline_match=True; post_manifest_file_change=False |  			%c[default]The portrait of your character. 		 |  			%c[default]你角色的肖像。 		 |
| configs/text/eng/st_mm_faction_select.xml / st_mm_ck_azazel_mode_desc | stale-report | source_hash_match=False output_hash_match=False pipeline_match=True; post_manifest_file_change=False |  			%c[default]In Azazel mode, death is not the end.\n 			\nLike the demon Azazel you will possess a new body when you die; taking over the form of another random stalker that really exists in the Zone.\n 			\nIf you have companions, you wi… |  			%c[default]在阿扎泽尔模式中，死亡并非终点。\n\n就像恶魔阿扎泽尔一样，你死亡后会获得一个新躯体；以在禁区中真实存在的另一个随机潜行者形态占据它。\n\n如果你有同伴，你就会成为他们中的一个。这个功能对铁人模式和/或生存模式非常契合。\n \n%c[200,200,50,50]• %c[default]与故事模式不兼容。 		 |
| configs/text/eng/st_mm_faction_select.xml / st_mm_ck_campfire_desc | stale-report | source_hash_match=False output_hash_match=False pipeline_match=True; post_manifest_file_change=False |  			%c[default]If the campfire save mode is enabled, you can save your game only near lit campfires or through the cooking menu, or by auto-saving when moving between locations. 			\n \n%c[200,200,50,50]• %c[default]Normal saves and console… |  			%c[default]如果营地篝火存档模式开启，你只能在点燃的篝火附近或通过烹饪菜单保存游戏，或者在不同地点之间移动时自动保存。\n\n%c[200,200,50,50]• %c[default]普通存档和控制台功能已禁用。\n\n%c[200,200,200,50]• %c[default]在地下地点或没有篝火的地点里的存档不受限制。\n\n%c[200,50,200,50]• %c[default]兼容所有其他模式。 		 |
| configs/text/eng/st_mm_faction_select.xml / st_mm_ck_conditions_desc | stale-report | source_hash_match=False output_hash_match=False pipeline_match=True; post_manifest_file_change=False |  			%c[default]Agony mode will prevent you from saving your progress if you're: 			\n%c[200,200,200,50]• %c[default]Injured 			\n%c[200,200,200,50]• %c[default]Bleeding 			\n%c[200,200,200,50]• %c[default]Irradiated 			\n%c[200,200,200,50]•… |  			%c[default]痛苦模式会阻止你保存进度，当你处于：\n%c[200,200,200,50]• %c[default]受伤\t\t\t\n%c[200,200,200,50]• %c[default]出血\t\t\t\n%c[200,200,200,50]• %c[default]辐射伤害\t\t\t\n%c[200,200,200,50]• %c[default]与敌人交战中\t\t\t\n%c[200,200,200,50]• %c[default]处于辐射… |

#### WARN:source_and_output_non_well_formed（51）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/gameplay/character_desc_general_actor.xml /  | source-inherited | source=ExpatError: junk after document element: line 21, column 8; output=ExpatError: junk after document element: line 21, column 8; tolerant scanner retained events |  |  |
| configs/gameplay/character_desc_general_army.xml /  | source-inherited | source=ExpatError: not well-formed (invalid token): line 9, column 9; output=ExpatError: junk after document element: line 24, column 4; tolerant scanner retained events |  |  |
| configs/gameplay/character_desc_general_bandit.xml /  | source-inherited | source=ExpatError: not well-formed (invalid token): line 9, column 9; output=ExpatError: junk after document element: line 24, column 4; tolerant scanner retained events |  |  |
| configs/gameplay/character_desc_general_csky.xml /  | source-inherited | source=ExpatError: not well-formed (invalid token): line 1, column 10; output=ExpatError: junk after document element: line 25, column 4; tolerant scanner retained events |  |  |
| configs/gameplay/character_desc_general_dolg.xml /  | source-inherited | source=ExpatError: not well-formed (invalid token): line 9, column 9; output=ExpatError: junk after document element: line 24, column 4; tolerant scanner retained events |  |  |

#### WARN:unresolved_reference_register（1）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| 待确认_未解析引用.csv /  | output-introduced | register_rows=1949 reported_occurrences=3045 count_matches_both=1822 source_only_ids=10 absent_from_both=0; lexical identifier presence does not prove a missing translation |  |  |

#### WARN:untranslated_label_candidate（172）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/text/eng/st_items_mutant_parts.xml / mutant_chimera_head | true-translation-defect | short unchanged label/name may be untranslated or intentionally protected | Chimera pseudo-head | Chimera pseudo-head |
| configs/text/eng/st_items_mutant_parts.xml / mutant_controller_glas | true-translation-defect | short unchanged label/name may be untranslated or intentionally protected | Controller eye | Controller eye |
| configs/text/eng/st_items_mutant_parts.xml / mutant_fracture_hand | true-translation-defect | short unchanged label/name may be untranslated or intentionally protected | Fracture hand | Fracture hand |
| configs/text/eng/st_items_mutant_parts.xml / mutant_pseudogigant_eye | true-translation-defect | short unchanged label/name may be untranslated or intentionally protected | Pseudogiant eye | Pseudogiant eye |
| configs/text/eng/st_items_outfit.xml / ecolog_outfit_uniq_name | true-translation-defect | short unchanged label/name may be untranslated or intentionally protected | SSP-100M "Universal" | SSP-100M "Universal" |

#### WARN:xml_comments_changed（35）

| 文件 / ID | 归因 | 明细 | 源片段 | 产物片段 |
|---|---|---|---|---|
| configs/gameplay/character_desc_agroprom.xml /  | output-introduced | source_comments=5 output_comments=0; element structure is checked separately |  |  |
| configs/gameplay/character_desc_bar.xml /  | output-introduced | source_comments=29 output_comments=0; element structure is checked separately |  |  |
| configs/gameplay/character_desc_darkvalley.xml /  | output-introduced | source_comments=5 output_comments=0; element structure is checked separately |  |  |
| configs/gameplay/character_desc_deadcity.xml /  | output-introduced | source_comments=3 output_comments=0; element structure is checked separately |  |  |
| configs/gameplay/character_desc_escape.xml /  | output-introduced | source_comments=7 output_comments=0; element structure is checked separately |  |  |

## 7. 方法、复现与剩余风险

```bash
python "C:\STALKER-AiTranslate-2x\tools\audit_iwp_deep.py" --gamedata "C:\Users\Admin\Desktop\IWP\gamedata" --output-name "translated_hy_mt2"
```

worker Python（纯 stdlib，无 lxml）：

```bash
"C:\STALKER-AiTranslate-2x\tmp\audit_ind_venv\Scripts\python.exe" "C:\STALKER-AiTranslate-2x\tools\audit_iwp_deep.py" --gamedata "C:\Users\Admin\Desktop\IWP\gamedata"
```

本次 Python：`3.12.10`；可执行文件：`C:\Users\Admin\AppData\Local\STALKER Localization Toolkit\zh_voice\worker-env\Scripts\python.exe`。

- No model-based semantic/factual adequacy judgment; WARN collision/truncation/residue findings require human review.
- Lua is lexed, not executed; dynamic string construction and engine runtime behavior are outside scope.
- The tolerant scanner is not a complete XML 1.0 implementation; strict Expat failures and scanner anomalies remain explicit residual risks.
- Current provenance covers only recorded entries; inherited/older changed files without entry provenance are WARN, not silently treated as verified 2.0.30 output.
- Generated sgtat references are resolved before placeholder comparison; the CSV register is lexically reconciled across XML/script/LTX identifiers and may intentionally contain engine sentinels.
- mtime is supporting evidence only; SHA256 and source-to-output content reconciliation determine findings.
- Source-only files may be intentional reference-layer files and are not automatically missing translations.
- The old '20 XML' claim has no itemized 20-record evidence in the supplied old JSON.
- 报告中的 WARN 是待复核风险，不等同于已证实语义错误；BLOCK 是结构、完整性、占位符或明确未译等可复现硬失败。
- 完整文件清单、每条发现的未截断证据字段、旧 325 条逐项状态均在同一 JSON 中。
