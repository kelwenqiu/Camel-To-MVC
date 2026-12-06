package com.acme.mvc;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/**
 * RestOrderRoute 的 MVC 对照切片。
 *
 * <p>只做一件事：把 Camel rest("/orders") 的 5 个端点用 @RestController 重写，
 * 并保证对外行为（状态码、错误体、字段）与基线一致。用来演示
 * camel_parity.py 的「录制 → 回放 → 比对」闭环，不是完整迁移产物。
 */
@SpringBootApplication
public class MvcParityApplication {

    public static void main(String[] args) {
        SpringApplication.run(MvcParityApplication.class, args);
    }
}
