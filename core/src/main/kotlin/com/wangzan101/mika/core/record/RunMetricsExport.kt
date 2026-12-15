package com.wangzan101.mika.core.record

import kotlinx.serialization.Serializable
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File

/**
 * 质量面板的脱敏导出:只留指标(结局、用时、token、中断),不带目标原话、运行编号、回答、截图和账号信息。
 * 时间不写绝对时刻,只按时间窗过滤;同一次导出的每项按顺序排列,便于前后对比。
 */
object RunMetricsExport {
    const val FORMAT = 1

    fun json(runs: List<RunMetrics>, window: MetricsWindow, nowMs: Long): String {
        val selected = runs.filter { window.contains(it, nowMs) }
        val stats = RunStats.of(selected)
        return buildJsonObject {
            put("format", FORMAT)
            put("windowHours", window.hours)
            put("generatedAtMs", nowMs)
            put("runs", stats.runs)
            put("succeeded", stats.succeeded)
            put("interrupted", stats.interrupted)
            put("successRate", stats.successRate)
            put("interruptionRate", stats.interruptionRate)
            put("medianTotalMs", stats.medianTotalMs)
            put("medianFirstFeedbackMs", stats.medianFirstFeedbackMs)
            put("avgModelCalls", stats.avgModelCalls)
            put("avgTokens", stats.avgTokens)
            put("totalMs", stats.totalMs)
            put("modelMs", stats.modelMs)
            put("observeMs", stats.observeMs)
            put("actMs", stats.actMs)
            put("otherMs", stats.otherMs)
            put("inputTokens", selected.sumOf { it.inputTokens })
            put("outputTokens", selected.sumOf { it.outputTokens })
            put("cachedTokens", selected.sumOf { it.cachedTokens })
            put("failureClasses", buildJsonObject {
                selected.mapNotNull { it.failKind }.groupingBy { it }.eachCount().toSortedMap()
                    .forEach { (kind, count) -> put(kind, count) }
            })
            put("items", JsonArray(selected.map(::item)))
        }.toString()
    }

    /** 一次运行的脱敏小结:没有目标、编号、开始时刻和任何原文。 */
    private fun item(m: RunMetrics) = buildJsonObject {
        put("outcome", m.outcome)
        m.judged?.let { put("judged", it) }
        m.failKind?.let { put("failKind", it) }
        put("succeeded", m.succeeded)
        put("interrupted", m.interrupted)
        put("totalMs", m.totalMs)
        put("firstFeedbackMs", m.firstFeedbackMs)
        put("modelCalls", m.modelCalls)
        put("steps", m.steps)
        put("inputTokens", m.inputTokens)
        put("outputTokens", m.outputTokens)
        put("cachedTokens", m.cachedTokens)
        put("modelMs", m.modelMs)
        put("observeMs", m.observeMs)
        put("actMs", m.actMs)
        put("otherMs", m.otherMs)
        put("observeCalls", m.observeCalls)
        put("actCalls", m.actCalls)
    }
}

/**
 * 基线 B:固定 6 台设备、关闭核查标注跑完两个池的汇总。由 `tools/eval/mika_eval.py baseline` 生成,
 * 放在与运行小结同一个目录(`baseline-b.json`);没采集过时质量面板只说「尚未采集」。
 */
@Serializable
data class BaselineB(
    val version: String = "",
    val build: String = "",
    val generatedAt: String = "",
    val tuneSuccessRate: Double? = null,
    val holdoutSuccessRate: Double? = null,
    val costCnyMin: Double? = null,
    val costCnyMax: Double? = null,
) {
    companion object {
        const val FILE_NAME = "baseline-b.json"
        private val JSON = Json { ignoreUnknownKeys = true }

        /** 没有文件或读不出时返回 null(不会编造基线)。 */
        fun load(file: File): BaselineB? {
            if (!file.isFile) return null
            return runCatching { JSON.decodeFromString<BaselineB>(file.readText()) }.getOrNull()
        }
    }
}
