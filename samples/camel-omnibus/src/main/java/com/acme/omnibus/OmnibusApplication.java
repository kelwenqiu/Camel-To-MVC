package com.acme.omnibus;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * Camel 全量特性示例工程。
 *
 * <p>这个工程的存在目的不是业务，而是把 Camel 的各类入口、EIP、数据格式、表达式、
 * 配置项在一套可编译、可测试的代码里铺开，作为 Camel → Spring Boot MVC 转换的输入样本。
 * 每个 route 都有稳定的 routeId，转换后可以按 routeId 一对一核对。
 */
@SpringBootApplication
@EnableScheduling
public class OmnibusApplication {

    public static void main(String[] args) {
        SpringApplication.run(OmnibusApplication.class, args);
    }
}
