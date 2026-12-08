# 미 재무부 국채 금리 XML 고정본

`202611.xml` 은 미 재무부 Daily Treasury Par Yield Curve Rates XML
(`https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value_month=202611`)
을 2026-12-07 에 한 번 받아, 2026-11-10·12 두 항목만 남긴 것이다. 형식 시험용이다.

- **피드 `<updated>` 가 2026-11-24T08:56:12Z 인 오래된(캐시된) 사본이다.** 받은 날 원본은 11-23 까지만 있었고, 같은 날 다시 읽으면 11-30 까지 있었다(리뷰어 확인). 그래서 받은 자료가 오래된 사본일 수 있고, `treasury.freshness` 로 표시한다.
- 항목마다 있는 `<entry><updated>`(UTC, 마지막으로 고친 시각)도 이 사본에서는 모두 2026-11-24T08:56:12Z 이다. 2024·2025 피드도 모든 항목이 같은 시각으로 다시 찍혀 있어(리뷰어 확인), `<updated>` 는 공개 시각에 쓰지 않는다. 없음·일괄·항목마다 다름 세 경우는 테스트에서 문자열 치환으로 만든다.

- 2026-11-11(재향군인의 날)은 채권시장 휴장이라 원본에도 없다. NYSE 는 이날 열린다.
- 미국 정부 저작물(공개). 출처: U.S. Department of the Treasury.
