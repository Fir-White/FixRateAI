package ru.fixrate.field

import java.io.ByteArrayOutputStream
import org.junit.Assert.*
import org.junit.Test

class WorkspaceBlobTest {
    @Test fun `only reports completion after all bytes arrive in a bounded stream`() {
        val bytes = ByteArrayOutputStream()
        val transfer = WorkspaceBlob(bytes, 4)
        assertFalse(transfer.accept("size:4"))
        assertFalse(transfer.accept("chunk:YWJj"))
        assertFalse(transfer.accept("chunk:ZA=="))
        assertTrue(transfer.accept("end"))
        assertArrayEquals("abcd".toByteArray(), bytes.toByteArray())
        assertThrows(IllegalArgumentException::class.java) { transfer.accept("chunk:ZQ==") }
    }

    @Test fun `does not accept a false completion, oversized file or unknown command`() {
        assertThrows(IllegalArgumentException::class.java) { WorkspaceBlob(ByteArrayOutputStream(), 4).accept("size:5") }
        assertThrows(IllegalArgumentException::class.java) { WorkspaceBlob(ByteArrayOutputStream(), 4).accept("chunk:YWJj") }
        val transfer = WorkspaceBlob(ByteArrayOutputStream(), 4)
        transfer.accept("size:3")
        transfer.accept("chunk:YWJj".dropLast(2) + "I=")
        assertThrows(IllegalArgumentException::class.java) { transfer.accept("end") }
        assertThrows(IllegalArgumentException::class.java) { transfer.accept("delete") }
    }
}
