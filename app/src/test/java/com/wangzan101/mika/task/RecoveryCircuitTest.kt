package com.wangzan101.mika.task

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RecoveryCircuitTest {
    private val minute = 60_000L
    private val circuit = RecoveryCircuit(now = { 100 * minute }, windowMs = 10 * minute, limit = 3)

    @Test
    fun threeAbnormalRestartsWithinTenMinutesPauseRecovery() {
        var state = RecoveryCircuit.State()
        state = circuit.onAbnormalExit(state, 1 * minute)
        assertFalse(circuit.paused(state, 1 * minute))
        state = circuit.onAbnormalExit(state, 5 * minute)
        assertFalse(circuit.paused(state, 5 * minute))
        state = circuit.onAbnormalExit(state, 9 * minute)
        assertTrue(circuit.paused(state, 9 * minute))
        // 暂停从最后一次算 10 分钟
        assertTrue(circuit.paused(state, 18 * minute))
        assertFalse(circuit.paused(state, 20 * minute))
        assertEquals(10 * minute, circuit.remainingMs(state, 9 * minute))
    }

    @Test
    fun restartsSpreadBeyondWindowDoNotTrip() {
        var state = RecoveryCircuit.State()
        state = circuit.onAbnormalExit(state, 1 * minute)
        state = circuit.onAbnormalExit(state, 10 * minute)
        state = circuit.onAbnormalExit(state, 20 * minute)
        assertFalse(circuit.paused(state, 20 * minute))
        assertEquals(2, state.abnormalAtMs.size)
    }

    @Test
    fun duplicateExitRecordsAreIgnored() {
        var state = circuit.onAbnormalExit(RecoveryCircuit.State(), 4 * minute)
        val again = circuit.onAbnormalExit(state, 4 * minute)
        assertEquals(state, again)
        state = circuit.onAbnormalExit(again, 4 * minute)
        assertFalse(circuit.paused(state, 4 * minute))
    }

    @Test
    fun manualResumeClearsPauseButRemembersSeenExit() {
        var state = circuit.onAbnormalExit(RecoveryCircuit.State(), 1 * minute)
        state = circuit.onAbnormalExit(state, 2 * minute)
        state = circuit.onAbnormalExit(state, 3 * minute)
        assertTrue(circuit.paused(state, 3 * minute))
        val resumed = circuit.resume(state)
        assertFalse(circuit.paused(resumed, 3 * minute))
        assertEquals(3 * minute, resumed.lastSeenExitMs)
        assertEquals(emptyList<Long>(), resumed.abnormalAtMs)
    }
}
