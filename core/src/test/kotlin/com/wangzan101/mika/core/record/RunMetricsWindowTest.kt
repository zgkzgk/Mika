package com.wangzan101.mika.core.record

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.jsonArray

class RunMetricsWindowTest {
    private val now = 1_800_000_000_000L
    private fun run(id: String, hoursAgo: Long, outcome: String = "succeeded", ended: Boolean = true) = RunMetrics(
        runId = id,
        goal = "秘密目标 $id",
        startedAtMs = now - hoursAgo * 3_600_000L,
        totalMs = 10_000,
        ended = ended,
        outcome = outcome,
        failKind = if (outcome == "failed") "route" else null,
        inputTokens = 100,
        outputTokens = 50,
    )

    @Test
    fun windowKeepsOnlyRunsStartedInsideIt() {
        val runs = listOf(run("a", 1), run("b", 30), run("c", 100), run("d", 24 * 95))
        assertTrue(MetricsWindow.Hours24.contains(runs[0], now))
        assertTrue(!MetricsWindow.Hours24.contains(runs[1], now))
        val stats = RunStats.ofWindow(runs, MetricsWindow.Days7, now)
        assertEquals(2, stats.runs)
        assertEquals(2, stats.succeeded)
        assertEquals(0, stats.interrupted)
        assertEquals(2, RunStats.ofWindow(runs, MetricsWindow.Days7, now).runs)
        assertEquals(3, RunStats.ofWindow(runs, MetricsWindow.Days30, now).runs)
        assertEquals(3, RunStats.ofWindow(runs, MetricsWindow.Days90, now).runs)
    }

    @Test
    fun interruptionRateCountsUnfinishedAndErrors() {
        val stats = RunStats.of(listOf(
            run("ok", 1),
            run("error", 2, outcome = "error"),
            run("cancelled", 3, outcome = "cancelled"),
            run("unfinished", 4, outcome = "unfinished", ended = false),
        ))
        assertEquals(3, stats.interrupted)
        assertEquals(0.75, stats.interruptionRate, 0.0001)
    }

    @Test
    fun redactedExportHasNoGoalOrRunId() {
        val text = RunMetricsExport.json(listOf(run("secret-run", 1), run("bad", 2, outcome = "failed")), MetricsWindow.Days7, now)
        val root = Json.parseToJsonElement(text).jsonObject
        assertEquals(2, root["runs"]!!.jsonPrimitive.content.toInt())
        assertEquals(1, root["failureClasses"]!!.jsonObject["route"]!!.jsonPrimitive.content.toInt())
        assertTrue("secret-run" !in text)
        assertTrue("秘密目标" !in text)
        val item = root["items"]!!.jsonArray[0].jsonObject
        assertTrue("goal" !in item)
        assertTrue("runId" !in item)
        assertTrue("startedAtMs" !in item)
    }

    @Test
    fun baselineMissingMeansNotCollected() {
        assertNull(BaselineB.load(java.io.File("/definitely/missing/baseline-b.json")))
    }
}
