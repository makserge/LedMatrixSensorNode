@echo off
rem Starts daily_check.ps1 next to this file; all arguments are passed on (for example: -Share \192.168.8.233\share -All).
rem Scheduling with Task Scheduler is described at the top of daily_check.ps1. Nothing is registered by running this file.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0daily_check.ps1" %*
