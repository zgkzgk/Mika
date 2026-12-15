package com.wangzan101.mika.core.verify

/**
 * 回答里的数字、金额、日期和引文各标一处(界面按这个画「已核实 / 有 N 处对不上 / 未核实」)。
 * 标注只用运行里已经核对过的事实:[unconfirmed] 是核对后仍没找到出处的那几处,其余在核对过的回答里算已核实;
 * 没核对过(聊天、没有可核对的值)整条算未核实。
 */
data class AnswerAnnotation(val text: String, val kind: Kind, val status: Status) {
    enum class Kind { Number, Amount, Date, Quote }

    enum class Status { Verified, Mismatch, Unverified }
}

data class AnswerAnnotations(
    val items: List<AnswerAnnotation>,
    val reviewed: Boolean,
    val verified: Boolean,
) {
    val mismatches: Int get() = items.count { it.status == AnswerAnnotation.Status.Mismatch }
    val verifiedCount: Int get() = items.count { it.status == AnswerAnnotation.Status.Verified }
    val unverifiedCount: Int get() = items.count { it.status == AnswerAnnotation.Status.Unverified }

    /** 整条回答的结论:有对不上的算对不上,没核对过或没能核实算未核实,其余已核实。 */
    val status: AnswerAnnotation.Status
        get() = when {
            mismatches > 0 -> AnswerAnnotation.Status.Mismatch
            !reviewed || !verified -> AnswerAnnotation.Status.Unverified
            items.isEmpty() -> AnswerAnnotation.Status.Unverified
            else -> AnswerAnnotation.Status.Verified
        }

    /** 标注过的条数(没有可核对的值时为 0)。 */
    val claims: Int get() = items.size
}

/** 从回答正文和这次核对的结果算出标注;纯函数,不读证据、不调模型。 */
object AnswerMarks {
    private val QUOTED = Regex("「([^」]*)」|『([^』]*)』|“([^”]*)”|\"([^\"]*)\"|‘([^’]*)’")
    private val DATE = Regex(
        "(?<!\\d)(?:\\d{4}\\s*[-/年]\\s*\\d{1,2}(?:\\s*[-/月]\\s*\\d{1,2}\\s*[日号]?)?|\\d{4}\\.\\d{1,2}\\.\\d{1,2}" +
            "|\\d{1,2}\\s*月\\s*\\d{1,2}\\s*[日号]?|\\d{1,2}\\s*:\\s*\\d{2}(?:\\s*:\\s*\\d{2})?)(?!\\d)",
    )
    private val NUMBER = Regex("(?<!\\d)(?<!\\d[.,])\\d+(?:[.,]\\d+)*(?!\\d)([ \\t]*(?:[亿万]|千))?")
    private val UNIT_AFTER = Regex(
        "^\\s*(?:%|‰|元|块|角|美元|欧元|日元|港元|英镑|℃|°|度|公里|千米|米|厘米|毫米|公斤|千克|斤|克|吨|小时|分钟|秒|岁|英寸|折|星" +
            "|(?:km|cm|mm|kg|mAh|GB|MB|KB|TB)(?![A-Za-z]))",
    )
    private val CURRENCY_BEFORE = Regex("[¥$€£]\\s*$")
    private val BASIS = Regex("依据\\**\\s*[:：]")

    private data class Span(val start: Int, val end: Int, val text: String, val kind: AnswerAnnotation.Kind)

    fun of(answer: String, unconfirmed: List<String>, reviewed: Boolean, verified: Boolean): AnswerAnnotations {
        val basis = BASIS.find(answer)
        val body = if (basis == null) answer else answer.substring(0, basis.range.first)

        val spans = buildList {
            QUOTED.findAll(body).forEach { m ->
                val text = m.groupValues.drop(1).firstOrNull { it.isNotBlank() } ?: return@forEach
                add(Span(m.range.first, m.range.last + 1, text.trim(), AnswerAnnotation.Kind.Quote))
            }
            DATE.findAll(body).forEach { add(Span(it.range.first, it.range.last + 1, it.value.trim(), AnswerAnnotation.Kind.Date)) }
            // 把日期换成等长空格再找数字:偏移和 body 一致,引文和数字的重叠判断才不会错位
            val withoutDates = DATE.replace(body) { " ".repeat(it.value.length) }
            for (m in NUMBER.findAll(withoutDates)) {
                val after = withoutDates.substring(m.range.last + 1, minOf(withoutDates.length, m.range.last + 9))
                val before = withoutDates.substring(0, m.range.first)
                val currency = CURRENCY_BEFORE.containsMatchIn(before)
                val unit = m.groupValues[1].isNotBlank() || UNIT_AFTER.containsMatchIn(after)
                val decimal = '.' in m.value || ',' in m.value
                val long = m.value.substringBefore('.').substringBefore(',').length >= 3
                if (!currency && !unit && !decimal && !long) continue
                val start = if (currency) before.indexOfLast { it in "¥$€£" } else m.range.first
                add(Span(start, m.range.last + 1, body.substring(start, m.range.last + 1).trim(),
                    if (currency) AnswerAnnotation.Kind.Amount else AnswerAnnotation.Kind.Number))
            }
        }.filter { it.text.isNotBlank() }
            .sortedWith(compareBy({ it.start }, { -(it.end - it.start) }))

        // 引文优先占位,其余落在引文里的不再重复标
        val picked = mutableListOf<Span>()
        for (span in spans) {
            if (picked.any { span.start < it.end && span.end > it.start }) continue
            picked += span
        }
        val missing = unconfirmed.map(::norm).filter(String::isNotEmpty)
        val items = picked.sortedBy { it.start }.map { span ->
            val isMissing = missing.any { it.contains(norm(span.text)) || norm(span.text).contains(it) }
            val status = when {
                isMissing -> AnswerAnnotation.Status.Mismatch
                !reviewed -> AnswerAnnotation.Status.Unverified
                verified || missing.isNotEmpty() -> AnswerAnnotation.Status.Verified
                else -> AnswerAnnotation.Status.Unverified
            }
            AnswerAnnotation(span.text, span.kind, status)
        }.distinct()
        return AnswerAnnotations(items, reviewed, verified)
    }

    private fun norm(s: String) = s.filter { it.isLetterOrDigit() }
}
