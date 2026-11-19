// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Jesus Palencia <sinfallas@gmail.com> (Creado en Tecno Consultores)
package examples;

import static org.junit.jupiter.api.Assertions.assertEquals;

import com.intuit.karate.Results;
import com.intuit.karate.Runner;
import org.junit.jupiter.api.Test;

class ExamplesTest {

    @Test
    void testSequentialUi() {
        String propTags = System.getProperty("karate.tags", "");
        String envTags = System.getenv("KARATE_TAGS");
        String rawTags = !propTags.isBlank() ? propTags : (envTags != null && !envTags.isBlank() ? envTags : "~@ignore");

        Results results = Runner.path("classpath:examples/test/ui_business_flow.feature")
                .tags(rawTags)
                .parallel(1);
        assertEquals(0, results.getFailCount(), results.getErrorMessages());
    }
}
