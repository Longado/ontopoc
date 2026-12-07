# DP-20 dosing-pump controller: specification, version 1

This specification is invented for tests. The controller runs one dosing pump that draws from a tank through an inlet valve, with a flow sensor and a leak sensor on the line. Every clause is its own paragraph and starts with its number.

R1 Start-up

R1.1 When start_cmd changes from 0 to 1 while the pump is in Standby, the controller shall enter Priming.

R1.2 When the flow rate has stayed above 5 L/h for at least 3 s during Priming, the controller shall enter Dosing.

R1.3 If the flow rate is still at or below 5 L/h 20 s after start_cmd changed from 0 to 1, the controller shall enter Fault.

R2 Dose modes

R2.1 In dose modes 1, 5 and 6 the pump run command shall be 0.

R2.2 In dose modes 2 to 4, while the pump is Dosing, the pump run command shall be 1.

R2.3 When dose_mode is 6, the controller shall enter Maintenance.

R3 Tank level

R3.1 When the tank level falls below 10 %, the controller shall set the inlet valve command to 0 and the pump run command to 0.

R3.2 The refill request (tank level below 15 %) shall set the inlet valve command to 1.

R3.3 Unless the pump is in Maintenance, a tank level below 10 % shall be latched as dry_run in first_fault.

R4 Pressure and flow

R4.1 When the line pressure has stayed above 8 bar for at least 2 s, the controller shall enter Fault.

R4.2 While Dosing, when the flow rate has been more than 10 L/h below the flow setpoint for at least 5 s, the controller shall enter Fault.

R5 Leaks

R5.1 When leak_sensor changes from 0 to 1, the controller shall set leak_alarm to 1, then set the pump run command to 0, then set the inlet valve command to 0, in that order.

R5.2 After a leak, leak_alarm shall stay at 1 until fault_reset changes from 0 to 1 while leak_sensor is 0.

R6 Flushing

R6.1 When the pump run command has changed from 1 to 0 and 30 s have passed since, the inlet valve command shall be set to 0.

R6.2 From Flushing, the controller shall go to Standby once the pump run command has been 0 for 30 s.

R6.3 From Flushing, the controller shall go to Fault if leak_sensor is 1.

R7 Faults

R7.1 The first of leak, dry_run, overpressure and no_flow to occur shall be latched in first_fault until fault_reset changes from 0 to 1.

R7.2 In Fault the pump run command shall be 0, unless dose_mode is 6.

R8 Transitions

R8.1 The controller shall never go directly from Fault to Dosing.

R8.2 From Fault, when fault_reset changes from 0 to 1 and leak_alarm is 0, the controller shall enter Standby.

R9 References

R9.1 When the conditions of R4.1 hold during Priming, the controller shall also set the inlet valve command to 0.

R9.2 When the conditions above no longer hold, the inlet valve command shall return to 1.

R10 Stop

R10.1 When stop_cmd changes from 0 to 1, the controller shall set the pump run command to 0 and, if the tank level is below 20 %, also set the inlet valve command to 1.

R11 Fault inputs

R11.1 The controller shall enter Fault when flow_sensor_ok is 0, when leak_sensor is 1, or when the line pressure is above 9 bar.

R11.2 In dose mode 3 or 5, the pump run command shall be 0 while flow_sensor_ok is 0.

R12 Timing and accuracy

R12.1 The pump run command shall go to 0 within 200 ms of stop_cmd changing from 0 to 1.

R12.2 Dosing accuracy shall be kept with a hysteresis band that adapts to the viscosity of the fluid.
