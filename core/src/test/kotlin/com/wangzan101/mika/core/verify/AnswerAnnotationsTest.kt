package com.wangzan101.mika.core.verify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class AnswerAnnotationsTest {
    @Test
    fun marksNumbersAmountsDatesAndQuotes() {
        val answer = "今天 2026-10-23 在京东看到「小米 15」卖 ¥4,299,还有 12.5% 的折扣。"
        val marks = AnswerMarks.of(answer, emptyList(), reviewed = true, verified = true)
        assertTrue(marks.items.any { it.kind == AnswerAnnotation.Kind.Date && it.text.contains("2026") })
        assertTrue(marks.items.any { it.kind == AnswerAnnotation.Kind.Amount && it.text.contains("4,299") })
        assertTrue(marks.items.any { it.kind == AnswerAnnotation.Kind.Quote && it.text == "小米 15" })
        assertEquals(marks.items.size, marks.verifiedCount)
        assertEquals(AnswerAnnotation.Status.Verified, marks.status)
    }

    @Test
    fun mismatchesAreCountedAndOthersStayVerified() {
        val answer = "价格是 ¥99,库存 3 件,「今天发货」。"
        val marks = AnswerMarks.of(answer, listOf("¥99"), reviewed = true, verified = false)
        assertEquals(1, marks.mismatches)
        assertEquals(AnswerAnnotation.Status.Mismatch, marks.status)
        assertTrue(marks.items.first { it.text.contains("99") }.status == AnswerAnnotation.Status.Mismatch)
        assertTrue(marks.items.filterNot { it.text.contains("99") }.all { it.status == AnswerAnnotation.Status.Verified })
    }

    @Test
    fun unreviewedAnswerIsUnverified() {
        val marks = AnswerMarks.of("有 100 元和 2026-01-01 两个值", emptyList(), reviewed = false, verified = false)
        assertTrue(marks.items.isNotEmpty())
        assertEquals(AnswerAnnotation.Status.Unverified, marks.status)
        assertTrue(marks.items.all { it.status == AnswerAnnotation.Status.Unverified })
    }

    @Test
    fun basisSectionIsNotAnnotated() {
        val marks = AnswerMarks.of("价格 ¥88。依据:商品页 ¥88", emptyList(), reviewed = true, verified = true)
        assertEquals(listOf("¥88"), marks.items.map { it.text })
    }
}
