/* Two-core FreeRTOS-style demo (ESP-IDF API): tasks pinned to cores share data. */
#include <stdint.h>

typedef void (*TaskFunction_t)(void *);
typedef int BaseType_t;
typedef void *TaskHandle_t;
BaseType_t xTaskCreatePinnedToCore(TaskFunction_t fn, const char *name, uint32_t stack, void *arg,
                                   uint32_t prio, TaskHandle_t *handle, BaseType_t core);
void vTaskDelay(uint32_t ticks);
void GetSpinlock(uint32_t id);
void ReleaseSpinlock(uint32_t id);
void vTaskStartScheduler(void);

#define LOCK_STATS 1u

static uint32_t s_frameCount;           /* SHR-03: written on both cores without a lock */
static uint32_t s_stats[4];             /* protected by a spinlock: no finding */
volatile uint32_t g_adcRaw;
static uint32_t s_adcSum;
uint32_t g_lastSum;               /* SHR-04: the ADC interrupt preempts Com between read and reset */

static void Filter(uint32_t *window, uint32_t n)
{
    uint32_t buf[512];                  /* deep stack use for STR-06 */
    uint32_t i;
    for (i = 0u; i < n; i++) {
        buf[i] = window[i];
    }
    window[0] = buf[0];
}

static void ComTask(void *arg)
{
    (void)arg;
    for (;;) {
        s_frameCount++;
        g_lastSum = s_adcSum;
        s_adcSum = 0u;
        GetSpinlock(LOCK_STATS);
        s_stats[0]++;
        ReleaseSpinlock(LOCK_STATS);
        vTaskDelay(10u);
    }
}

static void CtrlTask(void *arg)
{
    uint32_t window[8];
    (void)arg;
    for (;;) {
        s_frameCount = 0u;
        GetSpinlock(LOCK_STATS);
        s_stats[1] = s_stats[0];
        ReleaseSpinlock(LOCK_STATS);
        Filter(window, 8u);
        vTaskDelay(1u);
    }
}

/* TIM-01 / TIM-02 / TIM-03: long, unbounded and blocking work in an interrupt. */
void ADC_IRQHandler(void)
{
    uint32_t i;
    uint32_t acc = 0u;
    for (i = 0u; i < 5000u; i++) {
        acc += g_adcRaw;
    }
    while (g_adcRaw == 0u) {
    }
    vTaskDelay(1u);
    g_adcRaw = acc;
    s_adcSum += acc;
}

int main(void)
{
    (void)xTaskCreatePinnedToCore(ComTask, "Com", 2048u, 0, 5u, 0, 0);
    (void)xTaskCreatePinnedToCore(CtrlTask, "Ctrl", 1024u, 0, 7u, 0, 1);
    vTaskStartScheduler();
    return 0;
}
